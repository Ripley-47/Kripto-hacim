import streamlit as st
import requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

st.set_page_config(
    page_title="Binance Hacim Radarı",
    page_icon="🎯",
    layout="wide",
)

TR_TZ = timezone(timedelta(hours=3))

STABLECOINS = {
    "USDT", "USDC", "FDUSD", "TUSD", "USDE", "DAI", "BUSD", "USDP",
    "PYUSD", "EUR", "EURI", "AEUR", "USD1", "RLUSD", "XUSD", "BFUSD",
    "USDS", "CRVUSD", "GUSD", "FRAX", "LUSD", "USTC"
}

BINANCE_ENDPOINTS = [
    "https://data-api.binance.vision",
    "https://api1.binance.com",
    "https://api2.binance.com",
    "https://api3.binance.com",
    "https://api.binance.com",
]


def format_price(p: float) -> str:
    if p >= 1000:
        return f"${p:,.0f}"
    if p >= 1:
        return f"${p:,.2f}"
    if p >= 0.01:
        return f"${p:.4f}"
    return f"${p:.6f}"


def format_vol_option(val: float) -> str:
    if val < 1:
        return f"{int(val * 1000)} Bin $+"
    return f"{int(val)} Milyon $+"


@st.cache_data(ttl=21600, show_spinner=False)
def get_cmc_top500(api_key: str):
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    headers = {
        "Accepts": "application/json",
        "X-CMC_PRO_API_KEY": api_key.strip(),
    }
    params = {"start": "1", "limit": "500", "convert": "USD"}
    resp = requests.get(url, headers=headers, params=params, timeout=20)
    if resp.status_code == 401:
        raise ValueError("CoinMarketCap API anahtarı geçersiz görünüyor.")
    resp.raise_for_status()
    data = resp.json().get("data", [])
    result = {}
    for item in data:
        sym = item["symbol"].upper()
        if sym not in result:
            result[sym] = {
                "rank": item["cmc_rank"],
                "name": item["name"],
                "symbol": sym,
            }
    return result


@st.cache_data(ttl=3600, show_spinner=False)
def get_working_binance_base():
    for base in BINANCE_ENDPOINTS:
        try:
            r = requests.get(f"{base}/api/v3/ping", timeout=5)
            if r.status_code == 200:
                return base
        except Exception:
            continue
    raise ConnectionError("Binance veri sunucularına şu an ulaşılamadı.")


@st.cache_data(ttl=21600, show_spinner=False)
def get_binance_usdt_symbols(base_url: str):
    r = requests.get(f"{base_url}/api/v3/exchangeInfo", timeout=20)
    r.raise_for_status()
    symbols = {}
    for s in r.json().get("symbols", []):
        if s.get("status") == "TRADING" and s.get("quoteAsset") == "USDT":
            base_asset = s.get("baseAsset", "").upper()
            symbols[base_asset] = s["symbol"]
    return symbols


def fetch_coin_klines(session: requests.Session, base_url: str, meta: dict, pair: str):
    try:
        r = session.get(
            f"{base_url}/api/v3/klines",
            params={"symbol": pair, "interval": "1h", "limit": 25},
            timeout=10,
        )
        if r.status_code != 200:
            return None
        klines = r.json()
        if not isinstance(klines, list) or len(klines) < 3:
            return None

        closed = klines[:-1]
        if len(closed) < 2:
            return None

        hourly_rows = []
        for idx, k in enumerate(closed):
            open_ts = datetime.fromtimestamp(k[0] / 1000, tz=TR_TZ)
            total_q = float(k[7])
            buy_q = float(k[10])
            sell_q = max(0.0, total_q - buy_q)
            buy_pct = (buy_q / total_q * 100) if total_q > 0 else 50.0
            prev_q = float(closed[idx - 1][7]) if idx > 0 else 0.0
            chg_pct = ((total_q - prev_q) / prev_q * 100) if (idx > 0 and prev_q > 0) else 0.0

            hourly_rows.append({
                "Saat (TSİ)": open_ts.strftime("%d.%m %H:00"),
                "Toplam Hacim (M$)": round(total_q / 1e6, 3),
                "Saatlik Değişim (%)": round(chg_pct, 1),
                "Alım (M$)": round(buy_q / 1e6, 3),
                "Satım (M$)": round(sell_q / 1e6, 3),
                "Alım Oranı (%)": round(buy_pct, 1),
            })

        vol_24h = sum(float(k[7]) for k in closed)
        buy_24h = sum(float(k[10]) for k in closed)
        sell_24h = max(0.0, vol_24h - buy_24h)
        net_24h = buy_24h - sell_24h
        buy_ratio = (buy_24h / vol_24h * 100) if vol_24h > 0 else 50.0

        last_h_vol = float(closed[-1][7])
        prev_h_vol = float(closed[-2][7])
        hourly_change = ((last_h_vol - prev_h_vol) / prev_h_vol * 100) if prev_h_vol > 0 else 0.0

        avg_h_vol = vol_24h / len(closed)
        vol_mult = (last_h_vol / avg_h_vol) if avg_h_vol > 0 else 0.0

        open_24h = float(closed[0][1])
        last_price = float(klines[-1][4])
        price_chg_24h = ((last_price - open_24h) / open_24h * 100) if open_24h > 0 else 0.0

        sym = meta["symbol"]
        return {
            "summary": {
                "CMC Sıra": meta["rank"],
                "Coin": sym,
                "Ad": meta["name"],
                "Fiyat": format_price(last_price),
                "24s Fiyat (%)": round(price_chg_24h, 2),
                "24s Hacim (M$)": round(vol_24h / 1e6, 2),
                "Hacim Katı": round(vol_mult, 2),
                "Saatlik Değişim (%)": round(hourly_change, 1),
                "Alım Oranı (%)": round(buy_ratio, 1),
                "24s Alım (M$)": round(buy_24h / 1e6, 2),
                "24s Satım (M$)": round(sell_24h / 1e6, 2),
                "Net Fark (M$)": round(net_24h / 1e6, 2),
                "Grafik": f"https://www.binance.com/tr/trade/{sym}_USDT?type=spot",
            },
            "hourly": hourly_rows,
        }
    except Exception:
        return None


def load_market_data(api_key: str):
    cmc_map = get_cmc_top500(api_key)
    base_url = get_working_binance_base()
    binance_map = get_binance_usdt_symbols(base_url)

    matched = [
        (meta, binance_map[sym])
        for sym, meta in cmc_map.items()
        if sym in binance_map
    ]
    matched.sort(key=lambda x: x[0]["rank"])

    summaries = []
    hourly_details = {}

    progress = st.progress(0, text="Binance hacim radarı taranıyor...")
    total = len(matched)
    session = requests.Session()

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = {
            executor.submit(fetch_coin_klines, session, base_url, meta, pair): meta["symbol"]
            for meta, pair in matched
        }
        done = 0
        for future in as_completed(futures):
            done += 1
            res = future.result()
            if res:
                summaries.append(res["summary"])
                hourly_details[res["summary"]["Coin"]] = res["hourly"]
            if done % 10 == 0 or done == total:
                progress.progress(
                    done / max(total, 1),
                    text=f"Taranıyor: {done}/{total} coin",
                )

    progress.empty()
    df = pd.DataFrame(summaries)
    if not df.empty:
        df = df.sort_values(by="24s Hacim (M$)", ascending=False).reset_index(drop=True)
    return df, hourly_details, datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M")


def render_clean_table(sub_df: pd.DataFrame, max_rows: int = 15, height: int = 440):
    cols = [
        "Coin",
        "Fiyat",
        "24s Fiyat (%)",
        "24s Hacim (M$)",
        "Hacim Katı",
        "Alım Oranı (%)",
        "Grafik",
    ]
    display_df = sub_df[cols].head(max_rows)
    st.dataframe(
        display_df,
        use_container_width=True,
        hide_index=True,
        height=height,
        column_config={
            "Coin": st.column_config.TextColumn("Coin"),
            "Fiyat": st.column_config.TextColumn("Fiyat"),
            "24s Fiyat (%)": st.column_config.NumberColumn("24s %", format="%+.2f%%"),
            "24s Hacim (M$)": st.column_config.NumberColumn("24s Hacim", format="%.2f M$"),
            "Hacim Katı": st.column_config.NumberColumn("Hacim Katı", format="%.2fx"),
            "Alım Oranı (%)": st.column_config.ProgressColumn(
                "Alım Oranı",
                format="%.1f%%",
                min_value=0.0,
                max_value=100.0,
            ),
            "Grafik": st.column_config.LinkColumn(
                "Binance",
                display_text="📈 Aç",
            ),
        },
    )


# --- UST BASLIK ---
st.title("🎯 Binance Hacim Radarı")

api_key = ""
try:
    api_key = st.secrets["CMC_API_KEY"]
except Exception:
    api_key = ""

if not api_key:
    with st.sidebar:
        api_key = st.text_input("CoinMarketCap API Anahtarı", type="password")

if not api_key:
    st.info("Devam etmek için Streamlit Secrets içine `CMC_API_KEY` ekleyin.")
    st.stop()

c_btn, c_vol, c_mode = st.columns([1.2, 1.5, 2.3])
with c_btn:
    refresh_clicked = st.button("🔄 Yenile", use_container_width=True, type="primary")
with c_vol:
    min_vol_m = st.selectbox(
        "Min. 24s Hacim",
        options=[0.4, 1.0, 5.0, 10.0, 25.0],
        index=0,
        format_func=format_vol_option,
        label_visibility="collapsed",
    )
with c_mode:
    sensitivity = st.radio(
        "Hassasiyet",
        options=["Sıkı (Net Sinyaller)", "Esnek (Daha Fazla Aday)"],
        horizontal=True,
        label_visibility="collapsed",
    )

if refresh_clicked or "market_df" not in st.session_state:
    try:
        df, details, updated_at = load_market_data(api_key)
        st.session_state["market_df"] = df
        st.session_state["hourly_details"] = details
        st.session_state["updated_at"] = updated_at
    except Exception as e:
        st.error(f"Veri alınırken hata oluştu: {e}")
        st.stop()

df = st.session_state["market_df"]
hourly_details = st.session_state["hourly_details"]
updated_at = st.session_state["updated_at"]

if df.empty:
    st.warning("Veri bulunamadı. Lütfen Yenile butonuna dokunun.")
    st.stop()

# Stabil coinleri ve dusuk hacimli sahte hareketleri ele
base_df = df[(~df["Coin"].isin(STABLECOINS)) & (df["24s Hacim (M$)"] >= min_vol_m)].copy()

is_strict = sensitivity.startswith("Sıkı")

# --- 3 STRATEJI FILTRESI ---
if is_strict:
    breakout_df = base_df[
        (base_df["Hacim Katı"] >= 2.0)
        & (base_df["Alım Oranı (%)"] >= 55.0)
        & (base_df["24s Fiyat (%)"] >= 0.0)
        & (base_df["24s Fiyat (%)"] <= 8.0)
    ].sort_values(by="Hacim Katı", ascending=False)

    accum_df = base_df[
        (base_df["24s Fiyat (%)"] >= -2.0)
        & (base_df["24s Fiyat (%)"] <= 3.0)
        & (base_df["Alım Oranı (%)"] >= 55.0)
        & (base_df["Net Fark (M$)"] > 0)
    ].sort_values(by="Alım Oranı (%)", ascending=False)

    sell_df = base_df[
        (base_df["Hacim Katı"] >= 2.0)
        & (base_df["Alım Oranı (%)"] <= 45.0)
    ].sort_values(by="Hacim Katı", ascending=False)
else:
    breakout_df = base_df[
        (base_df["Hacim Katı"] >= 1.5)
        & (base_df["Alım Oranı (%)"] >= 52.0)
        & (base_df["24s Fiyat (%)"] >= -2.0)
        & (base_df["24s Fiyat (%)"] <= 15.0)
    ].sort_values(by="Hacim Katı", ascending=False)

    accum_df = base_df[
        (base_df["24s Fiyat (%)"] >= -3.5)
        & (base_df["24s Fiyat (%)"] <= 5.0)
        & (base_df["Alım Oranı (%)"] >= 52.5)
        & (base_df["Net Fark (M$)"] > 0)
    ].sort_values(by="Alım Oranı (%)", ascending=False)

    sell_df = base_df[
        (base_df["Hacim Katı"] >= 1.5)
        & (base_df["Alım Oranı (%)"] <= 47.0)
    ].sort_values(by="Hacim Katı", ascending=False)

# --- OZET DURUM ---
vol_label = f"{int(min_vol_m * 1000)}K$" if min_vol_m < 1 else f"{int(min_vol_m)}M$"
st.caption(f"Son güncelleme: {updated_at} (TSİ) · İncelenen coin: {len(base_df)} (Min. {vol_label} hacim)")

m1, m2, m3 = st.columns(3)
m1.metric("🚀 Hacim Patlaması", f"{len(breakout_df)} coin")
m2.metric("🧲 Sessiz Toplama", f"{len(accum_df)} coin")
m3.metric("⚠️ Satış Baskısı", f"{len(sell_df)} coin")

# --- 4 SEKME ---
tab1, tab2, tab3, tab4 = st.tabs([
    f"🚀 Hacim Patlaması ({len(breakout_df)})",
    f"🧲 Sessiz Toplama ({len(accum_df)})",
    f"⚠️ Satış Baskısı ({len(sell_df)})",
    "🔍 Tüm Liste & Saatlik Detay",
])

with tab1:
    if is_strict:
        st.info("**Kural:** Son 1 saatlik hacim ortalamanın **2x+ katı**, alım oranı **%55+** ve fiyat henüz aşırı uçmamış (**%0 ile +%8** arası).")
    else:
        st.info("**Esnek Kural:** Son 1 saatlik hacim **1.5x+**, alım oranı **%52+** ve 24s fiyat **-%2 ile +%15** arası.")
    if breakout_df.empty:
        st.warning("Şu an bu kritere uyan coin yok. Üstten **Esnek** moda geçebilir veya bir sonraki saat başını bekleyebilirsiniz.")
    else:
        render_clean_table(breakout_df, max_rows=15)

with tab2:
    if is_strict:
        st.info("**Kural:** Fiyat yatay seyrederken (**-%2 ile +%3** arası) alım oranı **%55+** ve net para girişi pozitif olan coinler.")
    else:
        st.info("**Esnek Kural:** Fiyat **-%3.5 ile +%5** arası, alım oranı **%52.5+** ve net para girişi pozitif olan coinler.")
    if accum_df.empty:
        st.warning("Şu an bu kritere uyan coin yok. Üstten **Esnek** moda geçebilirsiniz.")
    else:
        render_clean_table(accum_df, max_rows=15)

with tab3:
    if is_strict:
        st.warning("**Uyarı Kuralı:** Son 1 saatlik hacim **2x+ katına** çıkmış ama işlemlerin çoğu **satış yönlü** (Alım **%45 ve altı**). Tuzak veya mal çıkışı riski taşıyabilir.")
    else:
        st.warning("**Esnek Uyarı Kuralı:** Son 1 saatlik hacim **1.5x+** ve alım oranı **%47 ve altı** (satış ağırlıklı).")
    if sell_df.empty:
        st.success("Şu an belirgin yüksek hacimli satış baskısı tespit edilen coin yok.")
    else:
        render_clean_table(sell_df, max_rows=15)

with tab4:
    search_q = st.text_input("Coin Ara (örn: BTC, ETH, SOL)", "")
    all_view = base_df.copy()
    if search_q.strip():
        q = search_q.strip().upper()
        all_view = all_view[
            all_view["Coin"].str.contains(q, case=False, na=False)
            | all_view["Ad"].str.contains(q, case=False, na=False)
        ]
    render_clean_table(all_view, max_rows=50, height=380)

    st.divider()
    st.subheader("⏱️ Saat Başı Alım / Satım Grafiği")
    coin_choices = all_view["Coin"].tolist() if not all_view.empty else base_df["Coin"].tolist()
    selected_coin = st.selectbox("Detayını görmek istediğiniz coini seçin:", coin_choices)

    if selected_coin and selected_coin in hourly_details:
        detail_df = pd.DataFrame(hourly_details[selected_coin])
        row = df[df["Coin"] == selected_coin].iloc[0]

        d1, d2, d3 = st.columns(3)
        d1.metric("24s Alım", f"{row['24s Alım (M$)']:.2f} M$")
        d2.metric("24s Satım", f"{row['24s Satım (M$)']:.2f} M$")
        d3.metric("Net Fark (Al-Sat)", f"{row['Net Fark (M$)']:+.2f} M$")

        chart_df = detail_df.set_index("Saat (TSİ)")[["Alım (M$)", "Satım (M$)"]]
        st.bar_chart(chart_df, color=["#00C853", "#FF5252"], use_container_width=True)
