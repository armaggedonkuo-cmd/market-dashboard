# -*- coding: utf-8 -*-
"""市場觀察面板 (Streamlit) — 台美股 + 持股 + 領先/情緒指標 + 經濟日曆"""
import io, re
import datetime as dt
import requests
import pandas as pd
import streamlit as st
import yfinance as yf

st.set_page_config(page_title="市場觀察", page_icon="chart", layout="centered")

# ============ 設定 ============
SHEET_ID = "103uVFwc34ljwZxauN2ClRxW5rMSo_BAHL3dNDwCH6HA"
USE_SHEET = True   # True=從 Google 試算表自動讀持股；讀不到自動退回下面寫死的清單

TW_FALLBACK = [
    ("富邦金", "2881.TW", 45.088), ("南亞", "1303.TW", 13.0),
    ("台灣50", "0050.TW", 152.792), ("台積電", "2330.TW", 0.048),
    ("富邦采吉50", "006208.TW", 73.672),
]
US_FALLBACK = [("VOO", "VOO", 148.95), ("VT", "VT", 379.20), ("BND", "BND", 193.81)]

INDICES = [("加權", "^TWII"), ("費半", "^SOX"), ("S&P 500", "^GSPC"),
           ("Nasdaq", "^IXIC"), ("道瓊", "^DJI")]

# ============ 從試算表讀持股 ============
def _scell(r, j):
    return "" if (j is None or j >= len(r) or pd.isna(r[j])) else str(r[j]).strip()

def _find(cells, key, start=0):
    for j in range(start, len(cells)):
        if key in str(cells[j]):
            return j
    return None

def _parse_tables(df):
    rows = [[("" if pd.isna(x) else str(x)).strip() for x in df.iloc[i].tolist()]
            for i in range(len(df))]
    tw, us = [], []
    hi = next((i for i, r in enumerate(rows) if any("代號" in c for c in r)), None)
    if hi is None:
        return tw, us
    h = rows[hi]
    tw_name, tw_code = _find(h, "名稱"), _find(h, "代號")
    tw_lot = _find(h, "張數", (tw_code or 0) + 1)
    us_name = _find(h, "名稱", (tw_lot or 0) + 1)   # 同列第二組=左右並排
    if us_name is not None:
        us_lot, us_hi = _find(h, "張數", us_name + 1), hi
    else:                                            # 否則=上下堆疊
        us_hi = next((i for i, r in enumerate(rows)
                      if any("張數" in c for c in r) and not any("代號" in c for c in r)), None)
        if us_hi is not None:
            us_name = _find(rows[us_hi], "名稱")
            us_lot = _find(rows[us_hi], "張數")
            if us_name is None:
                us_name = 0
    # 台股
    for r in rows[hi + 1:]:
        name, code = _scell(r, tw_name), _scell(r, tw_code)
        if not name:
            break
        if re.fullmatch(r"\d{1,3}", code):
            code = code.zfill(4)
        if not re.fullmatch(r"\d{3,6}", code):
            continue
        try:
            tw.append((name, code + ".TW", float(_scell(r, tw_lot))))
        except Exception:
            pass
    # 美股
    if us_hi is not None and us_name is not None and us_lot is not None:
        for r in rows[us_hi + 1:]:
            tkr = _scell(r, us_name)
            if not tkr:
                break
            if not re.fullmatch(r"[A-Za-z.]{1,6}", tkr):
                continue
            try:
                us.append((tkr.upper(), tkr.upper(), float(_scell(r, us_lot))))
            except Exception:
                pass
    return tw, us

@st.cache_data(ttl=600, show_spinner=False)
def holdings_from_sheet():
    urls = [
        f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/export?format=csv",
        f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/gviz/tq?tqx=out:csv",
    ]
    diag = []
    for u in urls:
        try:
            r = requests.get(u, timeout=15, headers={"User-Agent": "Mozilla/5.0"})
            r.encoding = "utf-8"
            diag.append(f"[{u.split('/')[-1][:14]}] {r.status_code} {r.text[:110]!r}")
            df = pd.read_csv(io.StringIO(r.text), header=None, dtype=str)
            tw, us = _parse_tables(df)
            diag.append(f"  台股{len(tw)} 美股{len(us)}")
            if tw and us:
                return tw, us, ""
        except Exception as e:
            diag.append(f"  err={type(e).__name__}: {e}")
    raise ValueError(" || ".join(diag))

def load_holdings():
    if USE_SHEET:
        try:
            tw, us, _ = holdings_from_sheet()
            return tw, us, "試算表", ""
        except Exception as e:
            return TW_FALLBACK, US_FALLBACK, "內建清單", str(e)
    return TW_FALLBACK, US_FALLBACK, "內建清單", "USE_SHEET=False"

# ============ 報價 ============
@st.cache_data(ttl=600, show_spinner=False)
def get_quotes(symbols):
    out = {}
    data = yf.Tickers(" ".join(symbols))
    for s in symbols:
        price = prev = None
        try:
            fi = data.tickers[s].fast_info
            price = float(fi.last_price); prev = float(fi.previous_close)
        except Exception:
            try:
                h = yf.Ticker(s).history(period="5d")
                if len(h) >= 2:
                    price = float(h["Close"].iloc[-1]); prev = float(h["Close"].iloc[-2])
                elif len(h) == 1:
                    price = prev = float(h["Close"].iloc[-1])
            except Exception:
                pass
        out[s] = (price, prev)
    return out

@st.cache_data(ttl=900, show_spinner=False)
def get_fx_usdtwd():
    try:
        return get_quotes(["TWD=X"])["TWD=X"][0]
    except Exception:
        return None

@st.cache_data(ttl=1800, show_spinner=False)
def get_yield_curve():
    try:
        url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DGS10,DGS2"
        df = pd.read_csv(io.StringIO(requests.get(url, timeout=15).text))
        df = df.replace(".", pd.NA).dropna()
        last = df.iloc[-1]
        return float(last["DGS10"]), float(last["DGS2"]), str(last.iloc[0])
    except Exception:
        return None, None, None

@st.cache_data(ttl=1800, show_spinner=False)
def get_credit_spreads():
    """ICE BofA OAS（FRED）：HY=BAMLH0A0HYM2、IG=BAMLC0A0CM，單位 %。
    回傳最新值、約 1 週 / 1 月前的值與資料日期。"""
    try:
        start = (dt.date.today() - dt.timedelta(days=120)).isoformat()
        url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2,BAMLC0A0CM&cosd={start}"
        df = pd.read_csv(io.StringIO(requests.get(url, timeout=15).text))
        dcol = df.columns[0]
        df[dcol] = pd.to_datetime(df[dcol])
        for c in ("BAMLH0A0HYM2", "BAMLC0A0CM"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["BAMLH0A0HYM2"]).sort_values(dcol)
        last = df.iloc[-1]; ld = last[dcol]

        def ago(days, col):
            s = df[df[dcol] <= ld - pd.Timedelta(days=days)][col].dropna()
            return float(s.iloc[-1]) if len(s) else None

        ig = float(last["BAMLC0A0CM"]) if pd.notna(last["BAMLC0A0CM"]) else None
        return {"hy": float(last["BAMLH0A0HYM2"]), "hy_wk": ago(7, "BAMLH0A0HYM2"),
                "hy_mo": ago(30, "BAMLH0A0HYM2"), "ig": ig,
                "ig_mo": ago(30, "BAMLC0A0CM"), "date": ld.strftime("%Y-%m-%d")}
    except Exception:
        return None

def hy_level(v):
    """HY OAS 水準判讀（經驗門檻，非精確界線）"""
    if v < 3.5:
        return ("偏低（風險補償薄）", "#8a7d2a")
    if v < 5.0:
        return ("正常", "#15883f")
    if v < 7.0:
        return ("升高", "#d6342b")
    return ("信用壓力", "#d6342b")

def bp(now_v, then_v):
    return (now_v - then_v) * 100 if (now_v is not None and then_v is not None) else None

@st.cache_data(ttl=1800, show_spinner=False)
def get_us_putcall():
    """美股 put/call（CNN 資料端點，取自 CBOE 5日 put/call）"""
    try:
        url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
        headers = {
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36"),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Origin": "https://edition.cnn.com",
            "Referer": "https://edition.cnn.com/markets/fear-and-greed",
        }
        r = requests.get(url, headers=headers, timeout=15); r.raise_for_status()
        yv = float(r.json()["put_call_options"]["data"][-1]["y"])
        return yv if 0.2 <= yv <= 2.5 else None
    except Exception:
        return None

@st.cache_data(ttl=1800, show_spinner=False)
def get_taifex_pc():
    try:
        url = "https://www.taifex.com.tw/cht/3/pcRatioDown"
        raw = requests.get(url, timeout=15).content.decode("ms950", "ignore")
        rows = [l for l in raw.splitlines() if l and l[0].isdigit()]
        c = rows[0].split(",")
        return float(c[6]) / 100.0, float(c[3]) / 100.0, c[0]
    except Exception:
        return None, None, None

# ============ Put/Call 判讀 ============
def pc_sentiment(v, market):
    """回傳 (情緒標籤, css)。put/call 高=買權避險多=偏空；極端值反向。"""
    if v is None:
        return ("—", "mut")
    if market == "us":   # CBOE 全市場約 0.4–1.2
        if v >= 1.05:
            return ("偏空(避險濃)", "dn")
        if v <= 0.70:
            return ("偏多(樂觀)", "up")
        return ("中性", "mut")
    else:                # 台指期 未平倉比 約 1.0–1.5
        if v >= 1.30:
            return ("偏空(避險濃)", "dn")
        if v <= 1.00:
            return ("偏多(樂觀)", "up")
        return ("中性", "mut")

# ============ 經濟日曆（規則式，自動往後滾） ============
def gen_calendar(now):
    today = now.date(); out = []
    d = today
    while d.weekday() != 3:
        d += dt.timedelta(days=1)
    for k in range(6):
        out.append((f"{d + dt.timedelta(days=7*k)} 20:30", "us", "美國 初領失業金", "低", ""))
    for k in range(3):
        m = (today.month - 1 + k) % 12 + 1; y = today.year + (today.month - 1 + k) // 12
        out.append((f"{dt.date(y, m, 13)} 20:30", "us", "美國 CPI（約）", "高", "前值/預期見官方"))
        out.append((f"{dt.date(y, m, 14)} 20:30", "us", "美國 PPI（約）", "中", ""))
        out.append((f"{dt.date(y, m, 10)} 16:00", "tw", "台股 月營收截止", "中", ""))
    for ds in ["2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17"]:
        dd = dt.date.fromisoformat(ds) + dt.timedelta(days=1)
        out.append((f"{dd} 02:00", "us", "FOMC 利率決議+記者會", "高", ""))
    for ds in ["2026-09-17", "2026-12-17", "2027-03-18", "2027-06-17"]:
        out.append((f"{ds} 16:00", "tw", "台灣央行理監事會", "高", "季度"))
    nowstr = now.strftime("%Y-%m-%d %H:%M")
    return sorted([e for e in out if e[0] >= nowstr], key=lambda e: e[0])[:8]

# ============ 工具 ============
def fmt(n, d=0): return f"{n:,.{d}f}" if n is not None else "—"
def pct(n): return f"{n:+.2f}%" if n is not None else "—"

# ============ 抓資料 ============
TW_HOLDINGS, US_HOLDINGS, HSRC, HDBG = load_holdings()
all_syms = [s for _, s, _ in TW_HOLDINGS] + [s for _, s, _ in US_HOLDINGS] + [s for _, s in INDICES] + ["^VIX"]
quotes = get_quotes(all_syms)
fx = get_fx_usdtwd() or 31.5
y10, y2, ydate = get_yield_curve()
cs = get_credit_spreads()
us_pc = get_us_putcall()
pc_oi, pc_vol, pc_date = get_taifex_pc()

# ============ 樣式 ============
st.markdown("""
<style>
.block-container{padding-top:2.5rem;padding-bottom:3rem;max-width:640px;}
.sec{font-size:13px;color:#6b7785;font-weight:700;letter-spacing:1px;margin:18px 0 6px;border-left:3px solid #2563eb;padding-left:8px;}
.card{background:#fff;border:1px solid #e2e6ec;border-radius:14px;padding:12px 14px;margin-bottom:8px;color:#1a2029;}
.up{color:#15883f;font-weight:700;} .dn{color:#d6342b;font-weight:700;} .mut{color:#6b7785;font-size:12px;}
.big{font-size:26px;font-weight:800;}
.hrow{display:flex;justify-content:space-between;align-items:center;padding:7px 2px;border-top:1px solid #eef0f3;font-size:14px;}
.hrow:first-child{border-top:none;}
.hrow .r{text-align:right;} .hrow .r .px{font-weight:700;} .hrow .r .pl{font-size:11px;}
.flag{font-size:11px;font-weight:700;padding:1px 5px;border-radius:4px;margin-right:5px;}
.fus{background:#e6effd;color:#2563eb;} .ftw{background:#e3f4ea;color:#15883f;}
.tag{display:inline-block;font-size:12px;font-weight:800;}
</style>
""", unsafe_allow_html=True)

now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))
st.markdown(f"<div style='font-size:24px;font-weight:800;line-height:1.6;padding-top:4px'>市場觀察 "
            f"<span class='mut' style='font-weight:400'>{now:%Y/%m/%d %H:%M} 台北</span></div>",
            unsafe_allow_html=True)

# ============ 大盤 ============
st.markdown("<div class='sec'>大盤概覽</div>", unsafe_allow_html=True)
cols = st.columns(3)
for i, (name, sym) in enumerate(INDICES):
    price, prev = quotes.get(sym, (None, None))
    chg = (price - prev) / prev * 100 if price and prev else None
    with cols[i % 3]:
        st.metric(name, fmt(price, 2), pct(chg) if chg is not None else None)

# ============ 持股 ============
st.markdown(f"<div class='sec'>我的持股　<span class='mut' style='font-weight:400'>來源：{HSRC}</span></div>",
            unsafe_allow_html=True)
if HSRC == "內建清單" and HDBG:
    with st.expander("持股讀取除錯（點開看原因）"):
        st.code(HDBG)

def build_rows(holdings, is_tw):
    rows, tv, tt = [], 0.0, 0.0
    for name, sym, qty in holdings:
        price, prev = quotes.get(sym, (None, None))
        if price is None:
            rows.append((name, sym, qty, None, None, None, None)); continue
        mult = 1000 if is_tw else 1
        dpx = price - (prev or price); dpct = (dpx / prev * 100) if prev else 0.0
        v = qty * mult * price; t = qty * mult * dpx
        tv += v; tt += t
        rows.append((name, sym, qty, price, dpx, dpct, t))
    return rows, tv, tt

tw_rows, tw_val, tw_today = build_rows(TW_HOLDINGS, True)
us_rows, us_val, us_today = build_rows(US_HOLDINGS, False)
total = tw_val + us_val * fx; total_today = tw_today + us_today * fx
tp = (total_today / (total - total_today) * 100) if total - total_today else 0
cls = "up" if total_today >= 0 else "dn"
st.markdown(f"<div class='card'><div class='mut'>總市值（台幣）</div><div class='big'>NT$ {fmt(total)}</div>"
            f"<div>今日合計 <span class='{cls}'>{total_today:+,.0f}（{tp:+.2f}%）</span></div></div>",
            unsafe_allow_html=True)
c1, c2 = st.columns(2)
c1.metric(f"台股 ({len(TW_HOLDINGS)})", f"NT${fmt(tw_val)}",
          f"{tw_today:+,.0f} / {tw_today/(tw_val-tw_today)*100:+.2f}%" if tw_val - tw_today else None)
c2.metric("美股 (USD)", f"${fmt(us_val)}",
          f"{us_today:+,.0f} / {us_today/(us_val-us_today)*100:+.2f}%" if us_val - us_today else None)

def render_rows(rows, is_tw, head):
    unit = "張" if is_tw else "股"; cur = "" if is_tw else "$"
    html = f"<div class='mut' style='margin-top:6px'>{head}</div>"
    for name, sym, qty, price, dpx, dpct, t in rows:
        code = sym[:-3] if is_tw else sym
        if price is None:
            html += (f"<div class='hrow'><span>{name} <span class='mut'>{code} · {qty}{unit}</span></span>"
                     f"<span class='r mut'>—</span></div>"); continue
        c = "up" if dpx >= 0 else "dn"
        html += (f"<div class='hrow'><span>{name} <span class='mut'>{code} · {qty}{unit}</span></span>"
                 f"<span class='r'><span class='px'>{price:,.2f}</span> "
                 f"<span class='{c}'>{dpx:+.2f} / {dpct:+.2f}%</span>"
                 f"<div class='pl mut'>當日 <span class='{c}'>{cur}{t:+,.0f}</span></div></span></div>")
    return html

st.markdown("<div class='card'>" + render_rows(tw_rows, True, "台股")
            + render_rows(us_rows, False, "美股") + "</div>", unsafe_allow_html=True)

# ============ 投資報酬 ============
RET_VAL_TAB, RET_FLOW_TAB = "每日市值", "現金流"

def _sheet_csv(tab):
    from urllib.parse import quote
    url = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/gviz/tq"
           f"?tqx=out:csv&sheet={quote(tab)}")
    return pd.read_csv(io.StringIO(requests.get(url, timeout=15).text))

def _num(col):
    """試算表 CSV 匯出會帶千分位逗號(例如 "6,071,830"),要先去掉才轉得成數字"""
    return pd.to_numeric(col.astype(str).str.replace(",", "", regex=False).str.strip(),
                         errors="coerce")

def _pick(df, name, fallback):
    """依欄名取欄;gviz 會補一堆空欄,所以不能用位置硬取"""
    df.columns = [str(c).strip() for c in df.columns]
    if name in df.columns:
        return name
    real = [c for c in df.columns if c and not c.startswith("Unnamed")]
    return real[fallback] if len(real) > abs(fallback) else df.columns[fallback]

@st.cache_data(ttl=1800)
def get_return_data():
    try:
        v, f = _sheet_csv(RET_VAL_TAB), _sheet_csv(RET_FLOW_TAB)
    except Exception as e:
        return None, None, f"讀取失敗：{e}"
    try:
        vd, vt = _pick(v, "日期", 0), _pick(v, "合計台幣", -1)
        v = pd.DataFrame({"date": pd.to_datetime(v[vd], errors="coerce"),
                          "total": _num(v[vt])}).dropna().sort_values("date").reset_index(drop=True)
        fd, fa = _pick(f, "日期", 0), _pick(f, "金額台幣", 1)
        f = pd.DataFrame({"date": pd.to_datetime(f[fd], errors="coerce"),
                          "amt": _num(f[fa])}).dropna().sort_values("date").reset_index(drop=True)
        if len(v) < 2:
            return None, None, f"每日市值只讀到 {len(v)} 列"
        return v, f, None
    except Exception as e:
        return None, None, f"解析失敗：{e}"

def xirr(cfs):
    """cfs: [(date, amount)]，投入為負、期末市值為正。二分法求解。"""
    if len(cfs) < 2:
        return None
    t0 = cfs[0][0]
    npv = lambda r: sum(a / (1.0 + r) ** ((d - t0).days / 365.0) for d, a in cfs)
    lo, hi = -0.95, 10.0
    flo = npv(lo)
    if flo * npv(hi) > 0:
        return None
    for _ in range(200):
        m = (lo + hi) / 2.0
        fm = npv(m)
        if flo * fm <= 0:
            hi = m
        else:
            lo, flo = m, fm
    return (lo + hi) / 2.0

RET_WINDOWS = [("1W", 7), ("1M", 30), ("3M", 91), ("6M", 182),
               ("1Y", 365), ("3Y", 1095), ("5Y", 1825), ("自始", None)]

st.markdown("<div class='sec'>投資報酬</div>", unsafe_allow_html=True)
_vals, _flows, _err = get_return_data()

if _err or _vals is None:
    st.markdown(f"<div class='card mut'>報酬資料讀取失敗：{_err}</div>", unsafe_allow_html=True)
else:
    _lbl = st.radio("期間", [w[0] for w in RET_WINDOWS], index=7,
                    horizontal=True, label_visibility="collapsed")
    _days = dict(RET_WINDOWS)[_lbl]
    _end = _vals["date"].iloc[-1]
    _start = _vals["date"].iloc[0] if _days is None else _end - pd.Timedelta(days=_days)
    _w = _vals[_vals["date"] >= _start].reset_index(drop=True)

    if len(_w) < 2:
        st.markdown(
            f"<div class='card mut'>這個區間還沒有足夠的資料點。每日記錄從 "
            f"{_vals['date'].iloc[0]:%Y-%m-%d} 開始，更早的部分只有每月底一筆，"
            f"所以短區間要等每日資料累積起來才畫得出來。</div>", unsafe_allow_html=True)
    else:
        _v0, _vN = float(_w["total"].iloc[0]), float(_w["total"].iloc[-1])
        _d0, _dN = _w["date"].iloc[0], _w["date"].iloc[-1]
        _in = _flows[(_flows["date"] > _d0) & (_flows["date"] <= _dN)] if _flows is not None \
              else pd.DataFrame(columns=["date", "amt"])

        # 累計投入（期初市值 + 期間內淨投入），逐點計算
        _cum = [_v0 + float(_in[_in["date"] <= d]["amt"].sum()) for d in _w["date"]]
        _w = _w.assign(basis=_cum)
        _w["ret"] = _w["total"] / _w["basis"] - 1.0
        _basisN, _retN = _cum[-1], float(_w["ret"].iloc[-1])
        _pl = _vN - _basisN

        _cfs = [(_d0.to_pydatetime().date(), -_v0)]
        _cfs += [(r.date.to_pydatetime().date(), -float(r.amt)) for r in _in.itertuples()]
        _cfs += [(_dN.to_pydatetime().date(), _vN)]
        _cfs.sort(key=lambda x: x[0])
        _ann = xirr(_cfs)
        _yrs = (_dN - _d0).days / 365.0

        _c = "up" if _retN >= 0 else "dn"
        _ca = "up" if _pl >= 0 else "dn"
        m1, m2 = st.columns(2)
        with m1:
            st.markdown(f"<div class='card'><div class='mut'>年化報酬率（XIRR）</div>"
                        f"<div class='big {_c}'>{pct(_ann*100) if _ann is not None else '—'}</div>"
                        f"<div class='mut'>{_lbl} · {_yrs:.1f} 年</div></div>", unsafe_allow_html=True)
        with m2:
            st.markdown(f"<div class='card'><div class='mut'>期間報酬</div>"
                        f"<div class='big {_c}'>{pct(_retN*100)}</div>"
                        f"<div class='mut'>市值 {fmt(_vN)} ÷ 投入 {fmt(_basisN)}</div></div>",
                        unsafe_allow_html=True)
        st.markdown(f"<div class='card'><div class='hrow'><span>損益</span>"
                    f"<span class='r {_ca}'>{_pl:+,.0f}</span></div>"
                    f"<div class='hrow'><span>期初市值 <span class='mut'>{_d0:%Y-%m-%d}</span></span>"
                    f"<span class='r'>{fmt(_v0)}</span></div>"
                    f"<div class='hrow'><span>期間投入</span>"
                    f"<span class='r'>{fmt(_basisN - _v0)}</span></div></div>", unsafe_allow_html=True)

        try:
            import altair as alt
            GRN, RED = "#15883f", "#d6342b"
            _d = _w[["date", "ret", "total", "basis"]].copy()
            # 面積:clip 成正/負兩段,各自貼著零線填色
            _d["fpos"] = _d["ret"].clip(lower=0)
            _d["fneg"] = _d["ret"].clip(upper=0)
            # 線:用 NaN 斷開,Vega 會自動跳過,所以線在零線上下換色而不被拉平
            _d["lpos"] = _d["ret"].where(_d["ret"] >= 0)
            _d["lneg"] = _d["ret"].where(_d["ret"] < 0)
            _d["zero"] = 0.0

            # 橫軸刻度跟著區間長度走:短區間要看到日,長區間才用月
            _span = (_dN - _d0).days
            if _span <= 10:
                _xax = alt.Axis(format="%m-%d", tickCount={"interval": "day", "step": 1})
            elif _span <= 45:
                _xax = alt.Axis(format="%m-%d", tickCount={"interval": "day", "step": 5})
            elif _span <= 120:
                _xax = alt.Axis(format="%m-%d", tickCount={"interval": "week", "step": 2})
            elif _span <= 200:
                _xax = alt.Axis(format="%y-%m", tickCount={"interval": "month", "step": 1})
            elif _span <= 400:
                _xax = alt.Axis(format="%y-%m", tickCount={"interval": "month", "step": 2})
            else:
                _xax = alt.Axis(format="%y-%m", tickCount=5)
            _x = alt.X("date:T", title=None, axis=_xax)
            _tip = [alt.Tooltip("date:T", title="日期", format="%Y-%m-%d"),
                    alt.Tooltip("ret:Q", title="期間報酬", format="+.2%"),
                    alt.Tooltip("total:Q", title="市值", format=",.0f"),
                    alt.Tooltip("basis:Q", title="投入", format=",.0f")]
            _b = alt.Chart(_d).encode(x=_x)
            _ay = alt.Y("fpos:Q", title=None, axis=alt.Axis(format="+.0%"))
            _layers = [
                _b.mark_area(opacity=0.18, color=GRN).encode(y=_ay, y2="zero:Q"),
                _b.mark_area(opacity=0.18, color=RED).encode(y=alt.Y("fneg:Q", title=None), y2="zero:Q"),
                alt.Chart(_d).mark_rule(color="#9aa3ad", strokeDash=[3, 3]).encode(y="zero:Q"),
                _b.mark_line(strokeWidth=2, color=GRN).encode(y=alt.Y("lpos:Q", title=None), tooltip=_tip),
                _b.mark_line(strokeWidth=2, color=RED).encode(y=alt.Y("lneg:Q", title=None), tooltip=_tip),
            ]
            st.altair_chart(alt.layer(*_layers).resolve_scale(y="shared").properties(height=240),
                            use_container_width=True)
        except Exception:
            st.line_chart(_w.set_index("date")["ret"], height=240)

        st.caption("期間報酬＝期末市值 ÷（期初市值＋期間內投入）− 1；年化為該期間 XIRR（money-weighted），"
                   "與試算表上的算法一致。2026-11 以前只有每月底一筆，之後由 Apps Script 每日記錄。")

# ============ 情緒 / 領先 ============
st.markdown("<div class='sec'>情緒 / 領先指標</div>", unsafe_allow_html=True)
vixp = quotes.get("^VIX", (None, None))[0]
g1, g2 = st.columns(2)
with g1:
    if cs:
        lab, col = hy_level(cs["hy"])
        wk, mo = bp(cs["hy"], cs["hy_wk"]), bp(cs["hy"], cs["hy_mo"])
        def chg(v):   # 利差擴大=偏空=紅
            if v is None:
                return "—"
            c = "mut" if abs(v) < 1 else ("dn" if v > 0 else "up")
            return f"<span class='{c}'>{v:+.0f}bp</span>"
        ig_txt = f" · IG {cs['ig']:.2f}%" if cs["ig"] is not None else ""
        st.markdown(f"<div class='card'><div class='mut'>HY 信用利差（OAS）</div>"
                    f"<div class='big' style='color:{col}'>{cs['hy']:.2f}%</div>"
                    f"<div style='color:{col};font-weight:700'>{lab}</div>"
                    f"<div class='mut'>1週 {chg(wk)} · 1月 {chg(mo)}{ig_txt}</div>"
                    f"<div class='mut'>{cs['date']}</div></div>",
                    unsafe_allow_html=True)
    else:
        st.markdown("<div class='card mut'>信用利差讀取失敗</div>", unsafe_allow_html=True)
with g2:
    vtag = "平穩" if (vixp and vixp < 20) else ("中性" if (vixp and vixp < 28) else "升高")
    st.markdown(f"<div class='card'><div class='mut'>VIX 波動率</div><div class='big'>{fmt(vixp,2)}</div>"
                f"<div class='mut'>{vtag}</div></div>", unsafe_allow_html=True)

# 利差 × VIX 綜合判讀（以 HY 一個月變化 ±50bp 為門檻）
if cs and vixp:
    mo = bp(cs["hy"], cs["hy_mo"])
    widening = mo is not None and mo >= 50
    vix_hi = vixp >= 20
    if widening and not vix_hi:
        msg, c = "背離：債市利差擴大、股市仍平靜 — 需留意", "dn"
    elif widening and vix_hi:
        msg, c = "股債同步承壓：壓力已擴散至信用市場", "dn"
    elif vix_hi:
        msg, c = "股市波動升高、信用市場平穩：較可能是股市本身的短期衝擊", "mut"
    else:
        msg, c = "股債皆平穩", "up"
    st.markdown(f"<div class='card'><div class='mut'>利差 × VIX 判讀</div>"
                f"<div class='{c}' style='font-size:15px'>{msg}</div></div>", unsafe_allow_html=True)

p1, p2 = st.columns(2)
with p1:
    if pc_oi:
        lab, c = pc_sentiment(pc_oi, "tw")
        st.markdown(f"<div class='card'><div class='mut'>台指期 Put/Call <span class='tag {c}'>{lab}</span></div>"
                    f"<div class='big'>{pc_oi:.2f}</div>"
                    f"<div class='mut'>未平倉比 · 成交量 {pc_vol:.2f}（{pc_date}）</div></div>",
                    unsafe_allow_html=True)
    else:
        st.markdown("<div class='card mut'>台指期 Put/Call 讀取失敗</div>", unsafe_allow_html=True)
with p2:
    if us_pc is not None:
        lab, c = pc_sentiment(us_pc, "us")
        st.markdown(f"<div class='card'><div class='mut'>美股 Put/Call <span class='tag {c}'>{lab}</span></div>"
                    f"<div class='big'>{us_pc:.2f}</div>"
                    f"<div class='mut'>CBOE 5日（CNN 資料）</div></div>", unsafe_allow_html=True)
    else:
        st.markdown("<div class='card mut'>美股 Put/Call 讀取失敗</div>", unsafe_allow_html=True)

st.caption("HY 利差門檻：<3.5% 偏低、3.5–5% 正常、5–7% 升高、≥7% 信用壓力（經驗值）。Put/Call 判讀門檻 — 美股(CBOE)：≥1.05 偏空避險、≤0.70 偏多樂觀、之間中性；"
           "台指期(未平倉比)：≥1.30 偏空、≤1.00 偏多、之間中性。極端值常為反向訊號。")

if y10 and y2:
    spread = y10 - y2
    last_inv = dt.date(2024, 9, 5)
    months = (now.date().year - last_inv.year) * 12 + (now.date().month - last_inv.month)
    tag = "倒掛" if spread < 0 else "未倒掛"
    st.markdown(f"<div class='card'><div class='mut'>殖利率曲線 10Y-2Y（{ydate}）</div>"
                f"<div class='big'>{spread:+.2f}% <span class='mut' style='font-size:14px'>{tag}</span></div>"
                f"<div class='mut'>10Y {y10:.2f}% · 2Y {y2:.2f}%　|　最後倒掛 2024/9，距今約 {months} 個月</div></div>",
                unsafe_allow_html=True)

# ============ 經濟日曆 ============
st.markdown("<div class='sec'>經濟日曆（台北時間）</div>", unsafe_allow_html=True)
cal = "<div class='card'>"
for when, flag, name, imp, note in gen_calendar(now):
    fcls = "fus" if flag == "us" else "ftw"; flab = "美" if flag == "us" else "台"
    cal += (f"<div class='hrow'><span><span class='flag {fcls}'>{flab}</span>"
            f"<b>{when[5:]}</b> {name}</span>"
            f"<span class='mut'>{imp}{(' · ' + note) if note else ''}</span></div>")
cal += "</div>"
st.markdown(cal, unsafe_allow_html=True)

st.caption("資料：Yahoo Finance（延遲約15分）· FRED（ICE BofA OAS，落後約1個交易日）· CNN（美股 Put/Call）· TAIFEX。CPI/PPI 日期為約略，以官方為準。非投資建議。")
if st.button("重新整理"):
    st.cache_data.clear(); st.rerun()
