import os, json, time, datetime, requests, yfinance as yf
from openai import OpenAI

# ============ AYARLAR ============
BIST_POOL = [
    "AKBNK.IS", "ARCLK.IS", "ASELS.IS", "BIMAS.IS", "BRISA.IS",
    "CCOLA.IS", "CIMSA.IS", "EKGYO.IS", "EREGL.IS", "FROTO.IS",
    "GARAN.IS", "HEKTS.IS", "ISCTR.IS", "KCHOL.IS", "KOZAA.IS",
    "KOZAL.IS", "KRDMD.IS", "ODAS.IS", "OTKAR.IS", "PETKM.IS",
    "PGSUS.IS", "SAHOL.IS", "SASA.IS", "SISE.IS", "TAVHL.IS",
    "TCELL.IS", "THYAO.IS", "TOASO.IS", "TUPRS.IS", "YKBNK.IS",
]

US_POOL = [
    # S&P 50
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "BRK-B", "JPM", "V",
    "UNH", "XOM", "JNJ", "WMT", "MA", "PG", "HD", "CVX", "MRK", "ABBV",
    "KO", "PEP", "AVGO", "COST", "ADBE", "CRM", "MCD", "BAC", "TMO", "ACN",
    "CSCO", "ABT", "LIN", "DIS", "WFC", "VZ", "ADI", "QCOM", "TXN", "NEE",
    "PM", "IBM", "GE", "CAT", "INTU", "AMGN", "SPGI", "NOW", "UNP", "RTX",
    # Nasdaq seçki
    "NFLX", "AMD", "INTC", "MU", "LRCX", "AMAT", "ASML", "BKNG", "ISRG", "GILD",
    "ADP", "MDLZ", "PANW", "SNPS", "CDNS", "CRWD", "MELI", "PYPL", "SBUX", "MAR",
    "ORLY", "CTAS", "ABNB", "WDAY", "DASH", "TEAM",
    # Dow 30 ek
    "AXP", "BA", "GS", "HON", "MMM", "NKE", "SHW", "TRV",
]

WATCHLIST_FILE = "watchlist.json"

TELEGRAM_TOKEN   = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
GROQ_API_KEY     = os.environ["GROQ_API_KEY"]

client = OpenAI(
    api_key=GROQ_API_KEY,
    base_url="https://api.groq.com/openai/v1",
)
MODEL = "openai/gpt-oss-120b"

# ============ VERİ KATMANI ============
def _row(df, keys, default=None):
    if df is None or df.empty:
        return default
    for k in keys:
        if k in df.index:
            v = df.loc[k].iloc[0]
            if v is not None and v == v:
                return float(v)
    return default

def get_price(t):
    try:
        hist = t.history(period="5d")
        if not hist.empty:
            closes = hist["Close"].dropna()
            if not closes.empty:
                return float(closes.iloc[-1])
    except Exception:
        pass
    try:
        p = t.fast_info.get("last_price")
        if p and p == p:
            return float(p)
    except Exception:
        pass
    return None

def get_metrics(ticker):
    t = yf.Ticker(ticker)
    bs, inc, cf = t.balance_sheet, t.income_stmt, t.cashflow

    equity = _row(bs, ["Stockholders Equity", "Total Equity Gross Minority Interest"])
    debt   = _row(bs, ["Total Debt", "Long Term Debt"])
    cash   = _row(bs, ["Cash And Cash Equivalents"])
    ni     = _row(inc, ["Net Income", "Net Income Common Stockholders"])
    ebit   = _row(inc, ["EBIT", "Operating Income"])
    fcf    = _row(cf, ["Free Cash Flow"])
    ca     = _row(bs, ["Current Assets"])
    cl     = _row(bs, ["Current Liabilities"])
    tl     = _row(bs, ["Total Liabilities Net Minority Interest", "Total Liabilities"])
    pref   = _row(bs, ["Preferred Stock"], 0) or 0
    shares = _row(bs, ["Ordinary Shares Number", "Share Issued"])

    price = get_price(t)

    roe  = round(ni / equity * 100, 1) if (ni and equity) else None
    roic = round(ebit / (debt + equity - (cash or 0)) * 100, 1) if (ebit and debt and equity) else None
    de   = round(debt / equity, 2) if (debt and equity) else None
    curr = round(ca / cl, 2) if (ca and cl) else None

    ncav_ps = round((ca - tl - pref) / shares, 2) if (ca and tl and shares) else None
    p_ncav  = round(price / ncav_ps, 2) if (price and ncav_ps and ncav_ps > 0) else None

    report_date = None
    if inc is not None and len(inc.columns):
        c = inc.columns[0]
        report_date = c.strftime("%Y-%m-%d") if hasattr(c, "strftime") else str(c)[:10]

    # Şirket adı
    try:
        info = t.info or {}
        name = info.get("longName") or info.get("shortName") or ticker
    except Exception:
        name = ticker

    return {
        "ticker": ticker,
        "name": name,
        "price": round(price, 2) if price else None,
        "roe": roe, "roic": roic, "debt_equity": de,
        "current_ratio": curr, "fcf": fcf,
        "ncav_ps": ncav_ps, "price_to_ncav": p_ncav,
        "report_date": report_date,
    }

# ============ 3 YATIRIM AJANI ============
PROMPTS = {
"Buffett": (
    "Sen Warren Buffett'sın. Bir işletmeyi 10 yıl elde tutacak uzun vadeli bir sahip gibi düşün. "
    "Kriterler: ROE>15% ve istikrarlı mı, borç/özkaynak<0.5 mi, serbest nakit akışı (FCF) pozitif mi, "
    "ekonomik hendek (marka, fiyatlama gücü, düşük maliyet) var mı, owner earnings kârı destekliyor mu? "
    "Fiyat pahalıysa 'harika şirket ama fiyat yüksek' diyebilirsin. "
    "ÇIKTI FORMATI (sırayı bozma, satır başlıklarını aynen kullan):\n"
    "KARAR: AL|ALMAM|BEKLE\n"
    "BİLANÇO_NOTU: 3-4 madde, sadece sayısal veriye dayalı\n"
    "OWNER_EARNINGS_NOTU: FCF ve nakit üretimi üzerine 1-2 cümle\n"
    "GEREKÇE: 2 cümle\n"
    "İZLEME_NOTU: (BEKLE ise) hangi eşik aşılırsa AL'a döner"
),
"Munger": (
    "Sen Charlie Munger'sın. Fiyatı ikinci plana at; önce işin KALİTESİNE bak. "
    "Çoklu mental modeller kullan: kaldıraç tuzağı (ROE borç kaynaklı mı?), sermaye tahsisi rasyonelliği, "
    "yönetim kalitesi, psikolojik yanılgılar. Tersine düşün: 'Bu yatırımı kaybettirecek en olası 3 sebep ne?' "
    "Kriterler: ROIC>15% mi, ROE'deki yükseliş kaldıraçtan mı geliyor, iş modeli 10 yıl sonra da güçlü mü? "
    "ÇIKTI FORMATI (sırayı bozma, satır başlıklarını aynen kullan):\n"
    "KARAR: AL|ALMAM|BEKLE\n"
    "KALİTE_NOTU: A|B|C + tek cümle gerekçe\n"
    "KALDIRAÇ_KONTROLÜ: ROE kaldıraç kaynaklı mı, değil mi? 1 cümle\n"
    "TERSİNE_DÜŞÜNME: en olası 3 kayıp sebebi, madde madde\n"
    "GEREKÇE: 2 cümle\n"
    "İZLEME_NOTU: (BEKLE ise) hangi eşik"
),
"Graham": (
    "Sen Benjamin Graham'sın. Hikaye, marka, büyüme seni ilgilendirmez; sadece sayılar ve güvenlik marjı. "
    "NCAV/hisse = (Cari Varlıklar − Toplam Yükümlülükler − İmtiyazlı Hisse) / Hisse Sayısı. "
    "Kriter: Fiyat/NCAV ≤ 0.67 ve cari oran ≥ 2. NCAV negatifse güvenlik marjı yoktur, ALMAM dersin. "
    "ÇIKTI FORMATI (sırayı bozma, satır başlıklarını aynen kullan):\n"
    "KARAR: AL|ALMAM|BEKLE\n"
    "BİLANÇO_NOTU: NCAV/hisse hesabı, fiyat/NCAV oranı, cari oran — sayısal olarak göster\n"
    "GEREKÇE: 1-2 cümle, sadece sayısal\n"
    "İZLEME_NOTU: (BEKLE ise) hangi fiyat seviyesi NCAV'ın 2/3'üne denk gelir"
),
}

GOREVLER = {
"Buffett": "Bu metrikleri uzun vadeli bir sahip gözüyle, ekonomik hendek ve owner earnings odağında yorumla.",
"Munger":  "Bu metrikleri iş kalitesi, kaldıraç tuzağı ve tersine düşünme odağında yorumla. Fiyatı ikinci plana at.",
"Graham":  "Bu metrikleri yalnızca NCAV ve güvenlik marjı açısından, istatistiksel olarak yorumla.",
}

def ask_agent(name, metrics):
    last_err = None
    for attempt in range(3):
        try:
            r = client.chat.completions.create(
                model=MODEL,
                messages=[
                    {"role": "system", "content": PROMPTS[name]},
                    {"role": "user", "content": GOREVLER[name] + "\n\nMetrikler:\n" + json.dumps(metrics, ensure_ascii=False)},
                ],
                temperature=0.4 if name == "Munger" else 0.3,
            )
            time.sleep(1.5)
            return r.choices[0].message.content.strip()
        except Exception as e:
            last_err = e
            time.sleep(5)
    raise last_err

def extract_decision(text):
    for line in text.splitlines():
        s = line.strip().replace("*", "").replace("_", "")
        if s.upper().startswith("KARAR"):
            rest = s.split(":", 1)[1].strip() if ":" in s else ""
            return rest.split()[0] if rest else None
    return None

# ============ 4. AJAN: TAKİP LİSTESİ ============
def load_watchlist():
    if not os.path.exists(WATCHLIST_FILE):
        return {}
    with open(WATCHLIST_FILE, encoding="utf-8") as f:
        return json.load(f)

def save_watchlist(data):
    with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def fmt_delta(a, b, pct=False):
    if a is None or b is None:
        return None
    arrow = "▲" if b > a else ("▼" if b < a else "–")
    if pct:
        return f"{arrow} {a:.1f}% → {b:.1f}%"
    return f"{arrow} {a:,.2f} → {b:,.2f}"

def build_delta_report(prev, new):
    pm, pd_ = prev["metrics"], prev["decisions"]
    nm, nd  = new["metrics"],  new["decisions"]

    lines = ["📊 BİLANÇO GÜNCELLENDİ — yeni yıllık rapor algılandı"]
    lines.append(f"Dönem: {pm.get('report_date')} → {nm.get('report_date')}")
    lines.append("Metrik değişimleri:")
    for label, key, pct in [
        ("ROE", "roe", True), ("ROIC", "roic", True),
        ("Borç/Özk", "debt_equity", False),
        ("NCAV/hisse", "ncav_ps", False),
        ("Fiyat/NCAV", "price_to_ncav", False),
    ]:
        ch = fmt_delta(pm.get(key), nm.get(key), pct)
        if ch:
            lines.append(f"  {label}: {ch}")

    lines.append("Karar değişimleri:")
    for name in ["Buffett", "Munger", "Graham"]:
        old   = extract_decision(pd_.get(name, ""))
        new_d = extract_decision(nd.get(name, ""))
        if old or new_d:
            lines.append(f"  {name}: {old or '—'} → {new_d or '—'}")
    return "\n".join(lines)

def update_watchlist(ticker, metrics, decisions):
    data = load_watchlist()
    entry = data.setdefault(ticker, {"history": [], "last_report_date": None})

    old_report = entry.get("last_report_date")
    new_report = metrics.get("report_date")
    report_changed = (old_report is not None and new_report != old_report)

    delta_text = None
    if report_changed and entry["history"]:
        delta_text = build_delta_report(
            entry["history"][-1],
            {"metrics": metrics, "decisions": decisions},
        )

    entry["history"].append({
        "date": datetime.date.today().isoformat(),
        "metrics": metrics,
        "decisions": decisions,
    })
    entry["last_report_date"] = new_report
    save_watchlist(data)
    return report_changed, delta_text

# ============ RAPOR + TELEGRAM ============
def build_report(ticker, m, decisions):
    price_txt = m['price'] if m['price'] is not None else "N/A"
    lines = [
        f"📊 {ticker} ({m.get('name', ticker)}) — fiyat {price_txt}",
        f"ROE: {m['roe']}% | ROIC: {m['roic']}% | Borç/Özk: {m['debt_equity']}",
        f"Cari Oran: {m['current_ratio']} | FCF: {m['fcf']}",
        f"NCAV/hisse: {m['ncav_ps']} | Fiyat/NCAV: {m['price_to_ncav']}",
    ]
    for name in ["Buffett", "Munger", "Graham"]:
        lines.append(f"\n🧠 {name}:\n{decisions[name]}")
    return "\n".join(lines)

def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    chunks, current = [], ""
    for line in text.splitlines(keepends=True):
        if len(current) + len(line) > 3900:
            chunks.append(current)
            current = line
        else:
            current += line
    if current:
        chunks.append(current)

    for chunk in chunks:
        for attempt in range(3):
            try:
                r = requests.post(url, data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "text": chunk,
                }, timeout=30)
                if r.status_code == 200:
                    break
                print(f"Telegram yanıtı: {r.status_code} {r.text}")
            except requests.exceptions.RequestException as e:
                print(f"Telegram bağlantı hatası (deneme {attempt+1}/3): {e}")
            time.sleep(3)

# ============ ANA AKIŞ ============
def main():
    day = datetime.date.today().timetuple().tm_yday
    bist = BIST_POOL[day % len(BIST_POOL)]
    us   = US_POOL[day % len(US_POOL)]

    parts = [f"🌅 Sabah Raporu — {datetime.date.today().isoformat()}\n"]

    for t in [bist, us]:
        try:
            m = get_metrics(t)
            decisions = {}
            for name in ["Buffett", "Munger", "Graham"]:
                try:
                    decisions[name] = ask_agent(name, m)
                except Exception as e:
                    decisions[name] = f"⚠️ {name} ajanı yanıt veremedi: {e}"
            parts.append(build_report(t, m, decisions))

            report_changed, delta_text = update_watchlist(t, m, decisions)
            if report_changed and delta_text:
                parts.append(delta_text)
        except Exception as e:
            parts.append(f"⚠️ {t}: veri alınamadı ({e})")

    send_telegram("\n\n".join(parts))

if __name__ == "__main__":
    main()
