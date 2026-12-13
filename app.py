import streamlit as st
import requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

st.set_page_config(
    page_title="Binance İlk 500 Hacim Paneli",
    page_icon="📊",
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
        raise ValueError("CoinMarketCap API anahtarı geçersiz görünüyor. Lütfen anahtarı kontrol edin.")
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
    raise ConnectionError("Binance veri sunucularına şu an ulaşılamadı. Lütfen biraz sonra tekrar deneyin.")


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

        # Son mum hala acik oldugu icin kapanmis son 24 saati kullaniyoruz
        closed = klines[:-1] if len(klines) >= 25 else klines[:-1]
        if len(closed) < 2:
            return None

        hourly_rows = []
        hourly_vols_m = []
        for idx, k in enumerate(closed):
            open_ts = datetime.fromtimestamp(k[0] / 1000, tz=TR_TZ)
            total_q = float(k[7])
            buy_q = float(k[10])
            sell_q = max(0.0, total_q - buy_q)
            buy_pct = (buy_q / total_q * 100) if total_q > 0 else 50.0
            prev_q = float(closed[idx - 1][7]) if idx > 0 else 0.0
            chg_pct = ((total_q - prev_q) / prev_q * 100) if (idx > 0 and prev_q > 0) else 0.0

            hourly_vols_m.append(round(total_q / 1e6, 4))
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

        return {
            "summary": {
                "CMC Sıra": meta["rank"],
                "Coin": meta["symbol"],
                "Ad": meta["name"],
                "Fiyat ($)": last_price,
                "24s Fiyat (%)": round(price_chg_24h, 2),
                "24s Hacim (M$)": round(vol_24h / 1e6, 2),
                "Son 1s Hacim (M$)": round(last_h_vol / 1e6, 2),
                "Saatlik Değişim (%)": round(hourly_change, 1),
                "Hacim Katı": round(vol_mult, 2),
                "24s Alım (M$)": round(buy_24h / 1e6, 2),
                "24s Satım (M$)": round(sell_24h / 1e6, 2),
                "Net Fark (M$)": round(net_24h / 1e6, 2),
                "Alım Oranı (%)": round(buy_ratio, 1),
                "24s Saatlik Trend": hourly_vols_m,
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

    progress = st.progress(0, text="Binance saatlik hacim verileri çekiliyor...")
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
                    text=f"Binance verileri çekiliyor: {done}/{total} coin",
                )

    progress.empty()
    df = pd.DataFrame(summaries)
    if not df.empty:
        df = df.sort_values(by="24s Hacim (M$)", ascending=False).reset_index(drop=True)
    return df, hourly_details, datetime.now(TR_TZ).strftime("%d.%m.%Y %H:%M:%S")


# --- ARAYUZ ---
st.title("📊 Binance İlk 500 Hacim & Alım-Satım Takip Paneli")
st.caption("CoinMarketCap İlk 500 içindeki aktif Binance USDT pariteleri · Saat başı hacim değişimi ve 24s alım/satım analizi")

api_key = ""
try:
    api_key = st.secrets["CMC_API_KEY"]
except Exception:
    api_key = ""

if not api_key:
    with st.sidebar:
        st.warning("Streamlit Secrets içinde CMC_API_KEY bulunamadı.")
        api_key = st.text_input("CoinMarketCap API Anahtarı", type="password")

if not api_key:
    st.info("Devam etmek için Streamlit ayarlarından (Secrets) `CMC_API_KEY` değerini ekleyin veya sol menüye yapıştırın.")
    st.stop()

col_btn, col_info = st.columns([1, 4])
with col_btn:
    refresh_clicked = st.button("🔄 Verileri Yenile", use_container_width=True, type="primary")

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

with col_info:
    st.markdown(f"**Son güncelleme (TSİ):** `{updated_at}` · **Taranan Binance Coin Sayısı:** `{len(df)}`")

if df.empty:
    st.warning("Görüntülenecek veri bulunamadı. Lütfen 'Verileri Yenile' butonuna dokunun.")
    st.stop()

# --- FILTRELER ---
with st.expander("🔍 Filtreleme ve Sıralama Seçenekleri", expanded=True):
    f1, f2, f3, f4 = st.columns(4)
    with f1:
        search_text = st.text_input("Coin Ara (örn: BTC, SOL, PEPE)", "")
    with f2:
        min_vol_m = st.number_input("Min. 24s Hacim (Milyon $)", min_value=0.0, value=1.0, step=1.0)
    with f3:
        trend_filter = st.selectbox(
            "Saatlik Hacim Yönü",
            ["Tümü", "Sadece Artanlar (🟢)", "Sadece Azalanlar (🔴)", "Hacim Patlaması (2x+)"],
        )
    with f4:
        sort_by = st.selectbox(
            "Sıralama Kriteri",
            [
                "24s Hacim (M$)",
                "Saatlik Değişim (%)",
                "Hacim Katı",
                "Alım Oranı (%)",
                "Net Fark (M$)",
                "CMC Sıra",
            ],
        )

    c1, c2 = st.columns(2)
    with c1:
        hide_stables = st.checkbox("Stabil coinleri gizle (USDC, FDUSD vb.)", value=True)
    with c2:
        only_buy_pressure = st.checkbox("Sadece alım baskısı yüksek olanlar (Alım > %52)", value=False)

filtered = df.copy()
if hide_stables:
    filtered = filtered[~filtered["Coin"].isin(STABLECOINS)]
if search_text.strip():
    q = search_text.strip().upper()
    filtered = filtered[
        filtered["Coin"].str.contains(q, case=False, na=False)
        | filtered["Ad"].str.contains(q, case=False, na=False)
    ]
if min_vol_m > 0:
    filtered = filtered[filtered["24s Hacim (M$)"] >= min_vol_m]
if trend_filter == "Sadece Artanlar (🟢)":
    filtered = filtered[filtered["Saatlik Değişim (%)"] > 0]
elif trend_filter == "Sadece Azalanlar (🔴)":
    filtered = filtered[filtered["Saatlik Değişim (%)"] < 0]
elif trend_filter == "Hacim Patlaması (2x+)":
    filtered = filtered[filtered["Hacim Katı"] >= 2.0]
if only_buy_pressure:
    filtered = filtered[filtered["Alım Oranı (%)"] > 52.0]

ascending_sort = True if sort_by == "CMC Sıra" else False
filtered = filtered.sort_values(by=sort_by, ascending=ascending_sort).reset_index(drop=True)

# --- OZET KARTLAR ---
k1, k2, k3, k4 = st.columns(4)
k1.metric("Listelenen Coin", f"{len(filtered)}")
k2.metric("Toplam 24s Hacim", f"{filtered['24s Hacim (M$)'].sum():,.0f} M$")
buy_dom_count = int((filtered["Alım Oranı (%)"] > 50).sum()) if not filtered.empty else 0
k3.metric("Alım Baskılı Coin", f"{buy_dom_count} / {len(filtered)}")
if not filtered.empty:
    top_surge = filtered.sort_values(by="Saatlik Değişim (%)", ascending=False).iloc[0]
    k4.metric(
        "Saatlik En Çok Artan",
        f"{top_surge['Coin']}",
        f"{top_surge['Saatlik Değişim (%)']:+.1f}%",
    )
else:
    k4.metric("Saatlik En Çok Artan", "-")

# --- ANA TABLO ---
st.subheader("📋 24 Saatlik Hacim, Saatlik Değişim ve Alım/Satım Tablosu")
st.dataframe(
    filtered,
    use_container_width=True,
    hide_index=True,
    height=520,
    column_config={
        "CMC Sıra": st.column_config.NumberColumn("Sıra", format="#%d"),
        "Fiyat ($)": st.column_config.NumberColumn("Fiyat ($)", format="$%.4f"),
        "24s Fiyat (%)": st.column_config.NumberColumn("24s Fiyat", format="%+.2f%%"),
        "24s Hacim (M$)": st.column_config.NumberColumn("24s Hacim", format="%.2f M$"),
        "Son 1s Hacim (M$)": st.column_config.NumberColumn("Son 1s Hacim", format="%.2f M$"),
        "Saatlik Değişim (%)": st.column_config.NumberColumn("Saatlik Değ.", format="%+.1f%%"),
        "Hacim Katı": st.column_config.NumberColumn("24s Ort. Katı", format="%.2fx"),
        "24s Alım (M$)": st.column_config.NumberColumn("24s Alım", format="%.2f M$"),
        "24s Satım (M$)": st.column_config.NumberColumn("24s Satım", format="%.2f M$"),
        "Net Fark (M$)": st.column_config.NumberColumn("Net (Al-Sat)", format="%+.2f M$"),
        "Alım Oranı (%)": st.column_config.ProgressColumn(
            "Alım Baskısı",
            format="%.1f%%",
            min_value=0.0,
            max_value=100.0,
        ),
        "24s Saatlik Trend": st.column_config.BarChartColumn(
            "Son 24s Saatlik Hacim",
            help="Son 24 kapanan saatin saat başı hacim grafiği",
        ),
    },
)

# --- COIN BAZLI SAAT SAAT DETAY ---
st.divider()
st.subheader("⏱️ Seçili Coinin Saat Başı 24 Saatlik Hacim & Alım/Satım Detayı")

coin_list = filtered["Coin"].tolist() if not filtered.empty else df["Coin"].tolist()
selected_coin = st.selectbox("Saatlik detayını incelemek istediğiniz coini seçin:", coin_list)

if selected_coin and selected_coin in hourly_details:
    detail_df = pd.DataFrame(hourly_details[selected_coin])
    coin_row = df[df["Coin"] == selected_coin].iloc[0]

    m1, m2, m3, m4 = st.columns(4)
    m1.metric(f"{selected_coin} 24s Toplam Hacim", f"{coin_row['24s Hacim (M$)']:.2f} M$")
    m2.metric("24s Alım Hacmi", f"{coin_row['24s Alım (M$)']:.2f} M$")
    m3.metric("24s Satım Hacmi", f"{coin_row['24s Satım (M$)']:.2f} M$")
    m4.metric("24s Net Fark (Alım - Satım)", f"{coin_row['Net Fark (M$)']:+.2f} M$")

    chart_df = detail_df.set_index("Saat (TSİ)")[["Alım (M$)", "Satım (M$)"]]
    st.bar_chart(chart_df, color=["#00C853", "#FF5252"], use_container_width=True)

    st.dataframe(
        detail_df.iloc[::-1].reset_index(drop=True),
        use_container_width=True,
        hide_index=True,
        column_config={
            "Toplam Hacim (M$)": st.column_config.NumberColumn("Toplam Hacim", format="%.3f M$"),
            "Saatlik Değişim (%)": st.column_config.NumberColumn("Önceki Saate Göre", format="%+.1f%%"),
            "Alım (M$)": st.column_config.NumberColumn("Alım", format="%.3f M$"),
            "Satım (M$)": st.column_config.NumberColumn("Satım", format="%.3f M$"),
            "Alım Oranı (%)": st.column_config.ProgressColumn(
                "Alım Oranı",
                format="%.1f%%",
                min_value=0.0,
                max_value=100.0,
            ),
        },
    )
