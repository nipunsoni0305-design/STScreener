import pandas as pd
import requests, time, re, json, os
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed

import gspread
from google.oauth2.service_account import Credentials
from gspread_formatting import *

from nsepython import equity_history


# ---------- GOOGLE SHEETS ----------
def get_sheet():
    creds = json.loads(os.environ["GOOGLE_CREDS_JSON"])
    scope = ["https://www.googleapis.com/auth/spreadsheets"]
    client = gspread.authorize(
        Credentials.from_service_account_info(creds, scopes=scope)
    )
    return client.open("NIPUN_SUPERTREND_SHEET")


# ---------- NSE DATA ----------
def get_weekly_data(symbol):
    try:
        data = equity_history(symbol, "EQ", "01-01-2023", "01-01-2026")
        df = pd.DataFrame(data)

        df['CH_TIMESTAMP'] = pd.to_datetime(df['CH_TIMESTAMP'])
        df.set_index('CH_TIMESTAMP', inplace=True)

        df = df.resample('W').agg({
            'CH_OPENING_PRICE':'first',
            'CH_TRADE_HIGH_PRICE':'max',
            'CH_TRADE_LOW_PRICE':'min',
            'CH_CLOSING_PRICE':'last'
        }).dropna()

        df.columns = ['open','high','low','close']
        return df
    except:
        return None


# ---------- SUPERTREND ----------
def calc_supertrend(symbol):
    df = get_weekly_data(symbol)
    if df is None or len(df) < 20:
        return None

    ha_close = (df['open']+df['high']+df['low']+df['close'])/4
    ha_open = ha_close.copy()
    ha_open.iloc[0] = (df['open'].iloc[0]+df['close'].iloc[0])/2

    for i in range(1,len(df)):
        ha_open.iloc[i]=(ha_open.iloc[i-1]+ha_close.iloc[i-1])/2

    df['ha_close']=ha_close
    df['ha_open']=ha_open
    df['ha_high']=df[['high','ha_open','ha_close']].max(axis=1)
    df['ha_low']=df[['low','ha_open','ha_close']].min(axis=1)

    tr = pd.concat([
        df['ha_high']-df['ha_low'],
        (df['ha_high']-df['ha_close'].shift()).abs(),
        (df['ha_low']-df['ha_close'].shift()).abs()
    ],axis=1).max(axis=1)

    atr = tr.rolling(9).mean()

    hl2 = (df['ha_high']+df['ha_low'])/2
    upper = hl2 + 2*atr
    lower = hl2 - 2*atr

    direction=[1]
    for i in range(1,len(df)):
        if df['ha_close'].iloc[i] > upper.iloc[i-1]:
            direction.append(1)
        elif df['ha_close'].iloc[i] < lower.iloc[i-1]:
            direction.append(-1)
        else:
            direction.append(direction[-1])

    return "BUY" if direction[-1]==1 else "SELL"


# ---------- SCRAPER ----------
def parse_quarterly(soup):
    def row(name):
        for tr in soup.find_all("tr"):
            tds=tr.find_all("td")
            if tds and name in tr.text.lower():
                return [float(x.text.replace(",","").replace("%","")) for x in tds[1:] if x.text.strip()]
        return []

    sales=row("sales")
    profit=row("net profit")
    opm=row("opm")

    if len(sales)<5:
        return None

    def growth(a,b):
        return ((a-b)/abs(b))*100 if b else None

    return {
        "yoy_sales":growth(sales[-1],sales[-5]),
        "qoq_sales":growth(sales[-1],sales[-2]),
        "yoy_profit":growth(profit[-1],profit[-5]),
        "qoq_profit":growth(profit[-1],profit[-2]),
        "opm_latest":opm[-1] if len(opm)>=1 else None,
        "opm_prev":opm[-2] if len(opm)>=2 else None
    }


def fetch(symbol):
    try:
        url=f"https://www.screener.in/company/{symbol}/consolidated/"
        soup=BeautifulSoup(requests.get(url,timeout=10).text,"html.parser")

        def find(x):
            for li in soup.find_all("li"):
                if x.lower() in li.text.lower():
                    v=re.findall(r"\d+\.?\d*",li.text)
                    return float(v[0]) if v else None
            return None

        q=parse_quarterly(soup)
        if not q: return None

        return {
            **q,
            "roce":find("ROCE"),
            "roe":find("ROE"),
            "promoter":find("Promoter"),
            "fii":find("FII"),
            "dii":find("DII")
        }
    except:
        return None


# ---------- CONDITIONS ----------
def conditions(d):
    return [
        d["yoy_sales"]>=30 if d["yoy_sales"] else False,
        d["yoy_profit"]>=30 if d["yoy_profit"] else False,
        d["qoq_sales"]>=10 if d["qoq_sales"] else False,
        d["qoq_profit"]>=10 if d["qoq_profit"] else False,
        d["roce"]>15 if d["roce"] else False,
        d["roe"]>15 if d["roe"] else False,
        d["promoter"]>40 if d["promoter"] else False,
        d["opm_latest"]>d["opm_prev"] if d["opm_latest"] and d["opm_prev"] else False
    ]


# ---------- COLOR ----------
def apply_color(ws,row,score):
    if score>=6:
        c=Color(0.8,1,0.8)
    elif score>=1:
        c=Color(1,0.9,0.7)
    else:
        c=Color(1,0.8,0.8)

    format_cell_range(ws,f"A{row}:Z{row}",CellFormat(backgroundColor=c))


# ---------- PIPELINE ----------
def run_pipeline(task):
    sheet=get_sheet()
    ws=sheet.worksheet("Final_Buy")
    ws.clear()

    headers=["Symbol","C1","C2","C3","C4","C5","C6","C7","C8","Score"]
    ws.append_row(headers)

    stocks=["RELIANCE","TCS","INFY","HDFCBANK"]  # replace if needed

    results=[]
    with ThreadPoolExecutor(max_workers=6) as ex:
        futures={ex.submit(process,s):s for s in stocks}

        for i,f in enumerate(as_completed(futures)):
            r=f.result()
            if r:
                ws.append_row(r)
                apply_color(ws,i+2,r[9])

            task["msg"]=f"{i}/{len(stocks)}"


def process(symbol):
    st=calc_supertrend(symbol)
    if st!="BUY": return None

    d=fetch(symbol)
    if not d: return None

    cond=conditions(d)
    score=sum(cond)

    ticks=["✔" if c else "✖" for c in cond]

    return [symbol,*ticks,score]


# ---------- VIEW ----------
def get_final_buy_data():
    ws=get_sheet().worksheet("Final_Buy")
    data=ws.get_all_values()
    return data[0],data[1:]


# ---------- DIAGNOSTIC ----------
def run_diagnostic_logic(symbol):
    d=fetch(symbol)
    st=calc_supertrend(symbol)
    c=conditions(d) if d else None
    return {"symbol":symbol,"signal":st,"conditions":c,"data":d}