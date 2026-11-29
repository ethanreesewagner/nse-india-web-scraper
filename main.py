import os
import re
import time
from datetime import date, timedelta
from urllib.parse import urljoin

import requests
import undetected_chromedriver as uc

PAGE_URL = "https://www.bseindia.com/corporates/ann"
API_ROOT = "https://api.bseindia.com/BseIndiaAPI/api"
# Security Name filter: Reliance Industries Limited-500325
SCRIP_CODE = "500325"
# Date range to scrape (the page's own date fields default to today only).
FROM_DATE = date(2024, 1, 1)
TO_DATE = date.today()
# The BSE API rejects ranges longer than ~1 year, so query in smaller windows.
WINDOW_DAYS = 90
SUBMISSION_TYPES = (
    ("0", "Announcement", "AnnSubCategoryGetData/w"),
    ("1", "Announcement-xbrl", "XbrlAnnouncementCategory/w"),
)


def safe_folder(name):
    cleaned = (name or "Unknown").strip().replace("/", " - ").replace("\\", " - ")
    cleaned = re.sub(r'[<>:"|?*]', "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Unknown"


def pdf_url(item):
    attachment = (item.get("ATTACHMENTNAME") or "").strip()
    if attachment.lower().endswith(".pdf"):
        flag = item.get("PDFFLAG")
        if flag == 1:
            return urljoin(PAGE_URL, f"/xml-data/corpfiling/AttachHis/{attachment}")
        if flag == 2:
            news_dt = item.get("NEWS_DT") or ""
            year, month = news_dt[:4], str(int(news_dt[5:7]))
            return urljoin(
                PAGE_URL,
                f"/xml-data/corpfiling/CorpAttachment/{year}/{month}/{attachment}",
            )
        return urljoin(PAGE_URL, f"/xml-data/corpfiling/AttachLive/{attachment}")

    pdf_name = (item.get("PDF_NAME") or "").strip()
    if pdf_name.lower().split("?")[0].endswith(".pdf"):
        if pdf_name.startswith("http"):
            return pdf_name
        return urljoin("https://www.bseindia.com/", pdf_name.lstrip("/"))
    return None


def year_quarter(item):
    news_dt = item.get("NEWS_DT") or item.get("News_submission_dt") or ""
    year = news_dt[:4] or "Unknown"
    month = int(news_dt[5:7]) if len(news_dt) >= 7 else 0
    quarter = f"Q{(month - 1) // 3 + 1}" if month else "Unknown"
    return year, quarter


def date_windows(start, end, days=WINDOW_DAYS):
    while start <= end:
        stop = min(start + timedelta(days=days - 1), end)
        yield start.strftime("%Y%m%d"), stop.strftime("%Y%m%d")
        start = stop + timedelta(days=1)


def fetch_announcements(driver, endpoint, page, from_day, to_day, segment):
    url = (
        f"{API_ROOT}/{endpoint}?pageno={page}&strCat=-1&strPrevDate={from_day}"
        f"&strScrip={SCRIP_CODE}&strSearch=P&strToDate={to_day}&strType={segment}&subcategory=-1"
    )
    return driver.execute_async_script(
        """
        const url = arguments[0];
        const done = arguments[arguments.length - 1];
        fetch(url).then(r => r.json()).then(done).catch(e => done({error: String(e)}));
        """,
        url,
    )


def main():
    driver = uc.Chrome()
    pdf_count = 0
    try:
        driver.get(PAGE_URL)
        time.sleep(5)
        driver.set_script_timeout(90)
        segment_value, segment_label = driver.execute_script(
            """
            const segment = document.querySelector('[name="announcementType"]');
            return [segment.value, segment.options[segment.selectedIndex].text.trim()];
            """
        )

        session = requests.Session()
        session.headers["User-Agent"] = "Mozilla/5.0"
        for cookie in driver.get_cookies():
            session.cookies.set(cookie["name"], cookie["value"])

        seen = set()
        for _value, label, endpoint in SUBMISSION_TYPES:
            for from_day, to_day in date_windows(FROM_DATE, TO_DATE):
                print(f"{label}: {from_day} -> {to_day}")
                page = 1
                while True:
                    data = fetch_announcements(
                        driver, endpoint, page, from_day, to_day, segment_value
                    )
                    if data.get("error"):
                        raise RuntimeError(data["error"])
                    rows = data.get("Table") or []
                    if not rows:
                        break
                    for item in rows:
                        if str(item.get("SCRIP_CD", SCRIP_CODE)) != SCRIP_CODE:
                            continue
                        link = pdf_url(item)
                        if not link:
                            continue
                        year, quarter = year_quarter(item)
                        folder = os.path.join(
                            "pdfs",
                            safe_folder(segment_label),
                            safe_folder(label),
                            year,
                            quarter,
                            safe_folder(item.get("CATEGORYNAME")),
                            safe_folder(item.get("SUBCATNAME")),
                        )
                        os.makedirs(folder, exist_ok=True)
                        filename = link.split("/")[-1].split("?")[0]
                        path = os.path.join(folder, filename)
                        if link in seen or os.path.exists(path):
                            continue
                        seen.add(link)
                        print(f"Downloading {path}")
                        response = session.get(link, timeout=60)
                        response.raise_for_status()
                        if not response.content.startswith(b"%PDF"):
                            print(f"  Skipped (not a PDF): {link}")
                            continue
                        with open(path, "wb") as f:
                            f.write(response.content)
                        pdf_count += 1
                    page += 1
    finally:
        driver.quit()
        print(f"Total PDFs downloaded: {pdf_count}")


if __name__ == "__main__":
    main()
