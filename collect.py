"""Pilot: collect live PDF menus, validate their week, publish a transparent report."""
import os
import re
import ssl
import smtplib
from datetime import datetime
from email.message import EmailMessage
from html import escape
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright
from pypdf import PdfReader

RESTAURANTS = [
    ("Crème", "https://creme.se/meny"),
    ("Artilleriet", "https://restaurangartilleriet.se/meny"),
    ("Nybrogatan 38", "https://nybrogatan38.com/lunch"),
    ("Bakfickan", "https://www.ica.se/butiker/kvantum/taby/ica-kvantum-taby-c-1004250/tjanster/restaurang/"),
    ("Tysta Mari", "https://tystamari.nu/lunchmeny/"),
    ("Ullna Golf", "https://ullnagolf.se/restaurang/"),
    ("Tures", "https://tures.se/#menyer"),
    ("Karla Café", "https://karlacafe.com/veckans-lunch/"),
]
UNTAPPED = [


]
DAY_NAMES = ["Måndag", "Tisdag", "Onsdag", "Torsdag", "Fredag"]
OUT = Path("site")
OUT.mkdir(exist_ok=True)


def pdf_from_site(context, url):
    page = context.new_page()
    try:
        resp = page.goto(url, wait_until="domcontentloaded", timeout=35000)
        if not resp or resp.status >= 400:
            raise RuntimeError(f"Menysidan svarade HTTP {resp.status if resp else 'okänd'}")        
        if "nybrogatan38.com" in url:
            link = page.locator('a[href*=".pdf"]').first
        else:
            link = page.get_by_role(
                "link",
                name=re.compile(r"^lunch$", re.I)
            ).first

        link.wait_for(state="attached", timeout=12000)
        href = link.get_attribute("href")
        if not href:
            raise RuntimeError("Lunchlänken saknar href")
        pdf_url = urljoin(page.url, href)
        parsed = urlparse(pdf_url)
        if parsed.scheme != "https" or parsed.hostname != "static.thatsup.website" or not parsed.path.lower().endswith(".pdf"):
            raise RuntimeError("Lunchlänken pekar inte på förväntad PDF-värd")
        response = context.request.get(pdf_url, timeout=35000)
        if not response.ok:
            raise RuntimeError(f"PDF-hämtning gav HTTP {response.status}")
        content = response.body()
        if len(content) > 12 * 1024 * 1024 or not content.startswith(b"%PDF-"):
            raise RuntimeError("Ogiltig/för stor PDF")
        return pdf_url, content
    finally:
        page.close()

def hamta_bakfickan(context, url, week):
    page = context.new_page()

    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=35000
        )

        if not response or response.status >= 400:
            raise RuntimeError("Kunde inte öppna Bakfickans sida")

        text = page.locator("body").inner_text()
        print("BAKFICKAN-SIDA:", repr(text[:3000]))
        start = text.lower().find("dagens lunch bakfickan")
        if start == -1:
            raise RuntimeError("Lunchmenyn hittades inte")

        menu = text[start:]

        # Avsluta innan fikautbudet börjar
        end = menu.lower().find("för den fikasugna")
        if end != -1:
            menu = menu[:end]

        # Ta bort tomma rader
        menu = "\n".join(
            line.strip()
            for line in menu.splitlines()
            if line.strip()
        )

        match = re.search(
            r"\bV\.?\s*(\d{1,2})\b",
            menu,
            re.I
        )

        detected = int(match.group(1)) if match else None
        verified = detected == week

        return verified, detected, menu

    finally:
        page.close()
def hamta_tysta_mari(context, url, week):
    page = context.new_page()

    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=35000
        )

        if not response or response.status >= 400:
            raise RuntimeError("Kunde inte öppna Tysta Maris sida")

        text = page.locator("body").inner_text()

        start = text.lower().find("veckans husman")
        if start == -1:
            raise RuntimeError("Tysta Maris lunchmeny hittades inte")

        menu = text[start:]

        # Avsluta vid rubriken KONTAKT
        match_end = re.search(
            r"(?im)^\s*KONTAKT\s*$",
            menu
        )
        if match_end:
            menu = menu[:match_end.start()]

        # Ta bort tomma rader
        menu = "\n".join(
            line.strip()
            for line in menu.splitlines()
            if line.strip()
        )

        # Sök veckonummer i texten före lunchmenyn
        before_menu = text[:start]

        match = re.search(
            r"\bV\.?\s*(\d{1,2})\b",
            before_menu[-500:],
            re.I
        )

        detected = int(match.group(1)) if match else None
        verified = detected == week

        print("TYSTA-MARI-TEXT:", repr(menu[:1500]))
        print(
            "Tysta Mari:",
            "Verifierad" if verified else
            f"Veckonummer avviker: {detected}"
        )

        return verified, detected, menu

    finally:
        page.close()
def hamta_ullna(context, url, week):
    page = context.new_page()

    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=35000
        )

        if not response or response.status >= 400:
            raise RuntimeError("Kunde inte öppna Ullnas sida")

        text = page.locator("body").inner_text()

        start = text.lower().find("plat du jour")
        if start == -1:
            raise RuntimeError("Ullnas lunchmeny hittades inte")

        menu = text[start:]

        end = menu.lower().find("a la carte")
        if end != -1:
            menu = menu[:end]
        # Ta bort tomma rader
        menu = "\n".join(
            line.strip()
            for line in menu.splitlines()
            if line.strip()
        )
        match = re.search(
            r"\bvecka\s*(\d{1,2})\b",
            menu,
            re.I
        )

        detected = int(match.group(1)) if match else None
        verified = detected == week

        print("ULLNA-TEXT:", repr(menu[:1500]))
        print(
            "Ullna Golf:",
            "Verifierad" if verified else
            f"Veckonummer avviker: {detected}"
        )

        return verified, detected, menu

    finally:
        page.close()
def hamta_tures(context, url, week):
    page = context.new_page()

    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=35000
        )

        if not response or response.status >= 400:
            raise RuntimeError("Kunde inte öppna Tures sida")

        text = page.locator("body").inner_text()

        start = text.lower().find("veckans luncher")
        if start == -1:
            raise RuntimeError("Tures veckomeny hittades inte")

        menu = text[start:]

        # Avsluta innan restaurangbeskrivningen
        end = menu.lower().find("stockholms bästa mötesplats")
        if end != -1:
            menu = menu[:end]

        # Ta bort tomma rader
        menu = "\n".join(
            line.strip()
            for line in menu.splitlines()
            if line.strip()
        )
        match = re.search(
            r"\bvecka\s*(\d{1,2})\b",
            menu,
            re.I
        )

        detected = int(match.group(1)) if match else None
        verified = detected == week

        print("TURES-TEXT:", repr(menu[:1500]))
        print(
            "Tures:",
            "Verifierad" if verified else
            f"Veckonummer avviker: {detected}"
        )

        return verified, detected, menu

    finally:
        page.close()
def hamta_karla(context, url, week):
    page = context.new_page()

    try:
        response = page.goto(
            url,
            wait_until="domcontentloaded",
            timeout=35000
        )

        if not response or response.status >= 400:
            raise RuntimeError("Kunde inte öppna Karla Cafés sida")

        text = page.locator("body").inner_text()

        start = text.lower().find("veckans lunch v.")
        if start == -1:
            raise RuntimeError("Karla Cafés veckomeny hittades inte")

        menu = text[start:]

        # Avsluta före informationen om caféet
        match_end = re.search(
            r"(?im)^\s*Karla Café\s*$",
            menu
        )
        if match_end:
            menu = menu[:match_end.start()]

        # Ta bort tomma rader
        menu = "\n".join(
            line.strip()
            for line in menu.splitlines()
            if line.strip()
        )

        match = re.search(
            r"\bveckans lunch v\.?\s*(\d{1,2})\b",
            menu,
            re.I
        )

        detected = int(match.group(1)) if match else None
        verified = detected == week

        print("KARLA-TEXT:", repr(menu[:1500]))
        print(
            "Karla Café:",
            "Verifierad" if verified else
            f"Veckonummer avviker: {detected}"
        )

        return verified, detected, menu

    finally:
        page.close()
def parse_pdf(binary, week, pdf_url):
    reader = PdfReader(BytesIO(binary))
    text = "\n".join((p.extract_text() or "") for p in reader.pages[:4])
    print("PDF-TEXT:", repr(text[:1000]))
    # Restrict week detection to first 2000 chars and require an explicit week label.
    match = re.search(r"\b(?:vecka|v\.?)[\s:]*([0-9]{1,2})\b", text[:2000], re.I)
    if not match:
        filename = urlparse(pdf_url).path
        match = re.search(
            r"(?:vecka|v)[-_ ]?([0-9]{1,2})(?:\D|$)",
            filename,
            re.I
        )
    detected = int(match.group(1)) if match else None
    verified = detected == week
    # Preserve original unstructured text instead of guessing which dishes belong to a day.
    return verified, detected, text


def send_email(subject, html):
    fields = ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_TO", "MAIL_FROM"]
    if not all(os.getenv(f) for f in fields):
        print("E-post inte konfigurerad: HTML-rapporten publiceras ändå.")
        return
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ["MAIL_FROM"]
    msg["To"] = os.environ["MAIL_TO"]
    msg.set_content("Lunchrapport finns i HTML-versionen av detta mejl.")
    msg.add_alternative(html, subtype="html")
    port = int(os.environ["SMTP_PORT"])
    if port == 465:
        with smtplib.SMTP_SSL(os.environ["SMTP_HOST"], port, context=ssl.create_default_context(), timeout=25) as s:
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(os.environ["SMTP_HOST"], port, timeout=25) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
            s.send_message(msg)


def main():
    today = datetime.now(ZoneInfo("Europe/Stockholm"))
    year, week, _ = today.isocalendar()
    snippets = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        ctx = browser.new_context(locale="sv-SE", timezone_id="Europe/Stockholm", service_workers="block")
        for name, url in RESTAURANTS:
            try:
                if name == "Bakfickan":
                    verified, detected, text = hamta_bakfickan(
                        ctx, url, week
                    )

                    print("BAKFICKAN-TEXT:", repr(text[:1500]))
                    print(
                        "Bakfickan:",
                        "Verifierad" if verified else
                        f"Ej verifierad: vecka {detected}"
                    )

                    status = (
                        "Verifierad för denna vecka"
                        if verified else
                        f"Ej verifierad: vecka {detected}"
                    )

                    snippets.append(
                        f"<section><h2>Bakfickan</h2>"
                        f"<p>{escape(status)}</p>"
                        f"<pre>{escape(text) if verified else ''}</pre>"
                        f"</section>"
                    )
                    continue
                if name == "Tysta Mari":
                    verified, detected, text = hamta_tysta_mari(
                        ctx, url, week
                    )

                    status = (
                        "Verifierad för denna vecka"
                        if verified else
                        f"Aktualitet ej verifierad (webbplatsen anger vecka {detected})"
                    )

                    snippets.append(
                        f"<section><h2>Tysta Mari</h2>"
                        f"<p>{escape(status)}</p>"
                        f"<pre>{escape(text[:16000])}</pre>"
                        f"</section>"
                    )
                    continue
                if name == "Ullna Golf":
                    verified, detected, text = hamta_ullna(
                        ctx, url, week
                    )

                    status = (
                        "Verifierad för denna vecka"
                        if verified else
                        f"Aktualitet ej verifierad (webbplatsen anger vecka {detected})"
                    )

                    snippets.append(
                        f"<section><h2>Ullna Golf</h2>"
                        f"<p>{escape(status)}</p>"
                        f"<pre>{escape(text[:16000])}</pre>"
                        f"</section>"
                    )
                    continue
                if name == "Tures":
                    verified, detected, text = hamta_tures(
                        ctx, url, week
                    )

                    status = (
                        "Verifierad för denna vecka"
                        if verified else
                        f"Aktualitet ej verifierad (webbplatsen anger vecka {detected})"
                    )

                    snippets.append(
                        f"<section><h2>Tures</h2>"
                        f"<p>{escape(status)}</p>"
                        f"<pre>{escape(text[:16000])}</pre>"
                        f"</section>"
                    )
                    continue
                if name == "Karla Café":
                    verified, detected, text = hamta_karla(
                        ctx, url, week
                    )

                    status = (
                        "Verifierad för denna vecka"
                        if verified else
                        f"Aktualitet ej verifierad (webbplatsen anger vecka {detected})"
                    )

                    snippets.append(
                        f"<section><h2>Karla Café</h2>"
                        f"<p>{escape(status)}</p>"
                        f"<pre>{escape(text[:16000])}</pre>"
                        f"</section>"
                    )
                    continue
                pdf_url, binary = pdf_from_site(ctx, url)
                verified, detected, text = parse_pdf(binary, week, pdf_url)
                status = "Verifierad för denna vecka" if verified else f"Ej verifierad: PDF anger vecka {detected if detected is not None else 'okänd'}"
                print(f"{name}: {status}; {pdf_url}")
                # Show source PDF and raw selected text only if week has been verified.
                raw = f"<details><summary>Visa extraherad menytext</summary><pre>{escape(text[:16000])}</pre></details>" if verified else "<p>Ingen meny visas eftersom datumet inte har verifierats.</p>"
                snippets.append(f"<section><h2>{escape(name)}</h2><p class='{'good' if verified else 'warn'}'>{escape(status)}</p><p><a href='{escape(pdf_url, quote=True)}'>Öppna PDF</a></p>{raw}</section>")
            except Exception as exc:
                print(f"{name}: {exc}")
                snippets.append(f"<section><h2>{escape(name)}</h2><p class='warn'>Menyn kunde inte hämtas automatiskt: {escape(str(exc))}</p><p><a href='{escape(url, quote=True)}'>Restaurangens meny</a></p></section>")
        ctx.close()
        browser.close()
    for name, url in UNTAPPED:
        snippets.append(f"<section><h2>{escape(name)}</h2><p class='warn'>Inte ansluten till automatisk insamling i PDF-piloten.</p><p><a href='{escape(url, quote=True)}'>Öppna meny</a></p></section>")
    from datetime import datetime
    from zoneinfo import ZoneInfo

    updated_at = datetime.now(ZoneInfo("Europe/Stockholm")).strftime("%Y-%m-%d kl. %H:%M")
    html = f"""<!doctype html>
<html lang="sv">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Lunchpilot vecka {week}</title>
<style>
body {{
    font-family: Arial, sans-serif;
    background: #f5f7fa;
    color: #243247;
    margin: 0;
    padding: 20px;
}}
main {{
    max-width: 1100px;
    margin: auto;
}}
h1 {{
    color: #183153;
    margin-bottom: 8px;
}}
section {{
    background: white;
    border-radius: 12px;
    padding: 20px;
    margin: 18px 0;
    box-shadow: 0 2px 8px rgba(0,0,0,0.08);
}}
h2 {{
    color: #176b87;
}}
pre {{
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-family: inherit;
    line-height: 1.6;
}}
.good {{
    color: #176b43;
    font-weight: bold;
}}
.warn {{
    color: #a34700;
    font-weight: bold;
}}
</style>
</head>
<body>
<main>
<a href="https://github.com/caviarchampagne/stockholm-lunch/actions/workflows/lunch.yml" target="_blank" rel="noopener noreferrer" style="display:inline-block;background:#176b87;color:white;padding:12px 20px;border-radius:8px;text-decoration:none;font-weight:bold;margin-bottom:20px;">🔄 Uppdatera lunchmenyer</a>
<h1>🍽️ Lunchpilot</h1>
<p>Vecka {week}, {year}</p>
<p>🕒 Senast uppdaterad: {updated_at}</p>
{''.join(snippets)}
</main>
</body>
</html>"""
    (OUT / "index.html").write_text(html, encoding="utf-8")
    send_email(f"Lunchrapport vecka {week} ({year})", html)


if __name__ == "__main__":
    main()
