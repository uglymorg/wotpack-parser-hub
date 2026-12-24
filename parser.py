import os
import json
import re
import time
import base64
from datetime import datetime
import requests
import cloudscraper
from bs4 import BeautifulSoup

GITHUB_TOKEN = os.environ.get("GH_HUB_TOKEN")
CONFIG_FILE = "sites.json"

COMMON_BLACKLIST = {
    "WOTPACK", "STEAM", "DISCORD", "TELEGRAM", "HTTPS", "HTTP",
    "ANDROID", "IOS", "PC", "PS4", "PS5", "XBOX", "VK", "YOUTUBE"
}

def add_emoji(reward_text):
    low = reward_text.lower()
    if any(w in low for w in ["кристалл", "примогем", "камн", "нефрит", "полихром", "астрит", "алмаз", "гем"]):
        return f"💎 {reward_text}"
    if any(w in low for w in ["унц", "монет", "кредит", "денни", "мора", "моры", "золот", "серебр"]):
        return f"🪙 {reward_text}"
    if any(w in low for w in ["наука", "том", "опыт", "журнал", "книг", "запис"]):
        return f"📘 {reward_text}"
    if any(w in low for w in ["закладка", "крутк", "билет", "пропуск", "молитв", "сигнал", "призыв", "судьб"]):
        return f"🎟️ {reward_text}"
    if any(w in low for w in ["сундук", "набор", "ящик", "контейнер"]):
        return f"📦 {reward_text}"
    if any(w in low for w in ["концентрат", "зелье", "эликсир", "топливо", "смола", "энерги", "руд"]):
        return f"🧪 {reward_text}"
    if any(w in low for w in ["меч", "оружи", "клинок"]):
        return f"⚔️ {reward_text}"
    if "протогомункул" in low:
        return f"🧬 {reward_text}"
    if "серебряный путь" in low:
        return f"✨ {reward_text}"
    return f"🎁 {reward_text}"

def fetch_codes(scraper, url, extra_blacklist):
    resp = scraper.get(url, timeout=25)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    for bad in soup(["script", "style", "nav", "footer", "header"]):
        bad.decompose()
    for hdr in soup.find_all(["h2", "h3"]):
        if "устаревш" in hdr.get_text().lower():
            for sib in list(hdr.find_next_siblings()):
                sib.decompose()
            hdr.decompose()

    blacklist = COMMON_BLACKLIST.union({b.upper() for b in extra_blacklist})
    found = []
    seen_codes = set()

    # Учитываем регистр (в Геншине бывают коды вроде TsaritsasCallToArms)
    code_pattern = re.compile(
        r"^([A-Za-z0-9]{4,24})(?:\s*\([^)]*\))?(?:\s*совпадает\s*с\s*[A-Za-z0-9]+)?\s*[\u2014\u2013-]\s*(.+)$"
    )
    expired_pattern = re.compile(
        r"(ист[её]к\b|закончил|работал\s+до|не\s+работает(?!\s+на\s+сервер)|недействител|достиг\s+максимального)",
        re.IGNORECASE
    )

    for li in soup.find_all("li"):
        # Пропускаем элементы внутри старых скрытых спойлеров/архивов прошлых лет
        if li.find_parent(class_=re.compile(r"(spoiler|su-spoiler|lwptoc)", re.IGNORECASE)):
            continue

        text = " ".join(li.get_text(" ", strip=True).split())
        m = code_pattern.match(text)
        if not m:
            continue

        raw_code = m.group(1)
        code = raw_code.upper()
        if not re.search(r"[A-Z]", code) or code in blacklist or code in seen_codes:
            continue
        seen_codes.add(code)

        rest = m.group(2).strip()
        expired = bool(expired_pattern.search(rest))
        status = "expired" if expired else "active"

        # Ищем дату с годом (18.12.26) или без года (18.12)
        date_match = re.search(r"добавлен\s+(\d{2}\.\d{2})(?:\.(\d{2,4}))?", rest, re.IGNORECASE)
        if date_match:
            day_month = date_match.group(1)
            year = date_match.group(2) if date_match.group(2) else datetime.now().strftime("%y")
            if len(year) == 4:
                year = year[2:]
            date_str = f"Добавлен {day_month}.{year}"
        else:
            date_str = "Архив" if expired else f"Добавлен {datetime.now().strftime('%d.%m.%y')}"
        is_perm = bool(re.search(r"(постоянн|бессрочн)", rest, re.IGNORECASE))
        if is_perm and not date_match:
            date_str = "Постоянный"

        raw_rewards = re.split(r"\s*\(", rest, maxsplit=1)[0].strip().rstrip(".")
        parts = [p.strip() for p in raw_rewards.split(",") if p.strip()]
        rewards = [add_emoji(p[0].upper() + p[1:]) for p in parts] if parts else ["🎁 Награды уточняются"]

        note = "Срок действия промокода истёк" if expired else "Актуальный промокод"
        if expired and "активировался" in rest.lower():
            note_match = re.search(r"(активировался[^)]+)", rest, re.IGNORECASE)
            if note_match:
                note = f"Истёк ({note_match.group(1).strip().rstrip('.')})"

        found.append({
            "code": raw_code,
            "status": status,
            "date": date_str,
            "rewards": rewards,
            "note": note
        })

    return found

def parse_date_key(item):
    m = re.search(r"(\d{2})\.(\d{2})\.(\d{2,4})", item.get("date", ""))
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
        return (year, month, day)
    return (0, 0, 0)

def get_github_file(repo, file_path, branch):
    base = "https://api." + "github.com"
    api_url = f"{base}/repos/{repo}/contents/{file_path}?ref={branch}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json"
    }
    resp = requests.get(api_url, headers=headers, timeout=15)
    if resp.status_code == 404:
        return None, None
    resp.raise_for_status()
    payload = resp.json()
    content_str = base64.b64decode(payload["content"]).decode("utf-8")
    return json.loads(content_str), payload["sha"]

def update_github_file(repo, file_path, branch, new_data, sha):
    base = "https://api." + "github.com"
    api_url = f"{base}/repos/{repo}/contents/{file_path}"
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json"
    }
    json_str = json.dumps(new_data, ensure_ascii=False, indent=2) + "\n"
    encoded = base64.b64encode(json_str.encode("utf-8")).decode("utf-8")
    
    body = {
        "message": "Обновление промокодов",
        "content": encoded,
        "branch": branch
    }
    if sha:
        body["sha"] = sha

    resp = requests.put(api_url, headers=headers, json=body, timeout=15)
    resp.raise_for_status()

def process_site(scraper, site):
    name = site["name"]
    repo = site["repo"]
    branch = site.get("branch", "main")
    file_path = site.get("file_path", "codes.json")
    
    print(f"\n--- Проверяю: {name} ({repo}) ---")
    
    data, sha = get_github_file(repo, file_path, branch)
    is_new_file = False
    if data is None:
        print(f"[{name}] Файл {file_path} не найден в репозитории, создаю с нуля.")
        data = {"updated": "", "codes": []}
        is_new_file = True

    existing = {c["code"].upper(): c for c in data.get("codes", [])}
    changed = is_new_file

    scraped_codes = fetch_codes(scraper, site["url"], site.get("blacklist", []))
    print(f"[{name}] Найдено на странице: {len(scraped_codes)} кодов.")

    for item in reversed(scraped_codes):
        code_key = item["code"].upper()
        if code_key not in existing:
            data["codes"].insert(0, item)
            changed = True
            print(f"[{name}] + Новый код: {item['code']}")
        elif item["status"] == "expired" and existing[code_key]["status"] != "expired":
            existing[code_key]["status"] = "expired"
            existing[code_key]["note"] = item["note"]
            changed = True
            print(f"[{name}] - Истёк код: {item['code']}")

    active_list = [c for c in data["codes"] if c["status"] != "expired"]
    expired_list = [c for c in data["codes"] if c["status"] == "expired"]

    active_list.sort(key=lambda x: (x.get("date") != "Постоянный", parse_date_key(x)), reverse=True)

    for idx, c in enumerate(active_list):
        target_status = "new" if (idx == 0 and c.get("date") != "Постоянный") else "active"
        if c["status"] != target_status:
            c["status"] = target_status
            changed = True

    # Ограничиваем архив истекших до последних 10 штук, чтобы файл не раздувался
    expired_list = expired_list[:10]

    new_order = active_list + expired_list
    if new_order != data["codes"]:
        data["codes"] = new_order
        changed = True

    if changed:
        data["updated"] = f"Обновлено: {datetime.now().strftime('%d.%m.%Y')}"
        update_github_file(repo, file_path, branch, data, sha)
        print(f"[{name}] Успешно отправлено в GitHub!")
    else:
        print(f"[{name}] Изменений нет, пуш пропущен.")

def main():
    if not GITHUB_TOKEN:
        raise RuntimeError("Не найден секрет GH_HUB_TOKEN!")

    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        sites = json.load(f)

    scraper = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "desktop": True})

    for idx, site in enumerate(sites):
        try:
            process_site(scraper, site)
        except Exception as e:
            print(f"[ОШИБКА] Сбой при обработке {site.get('name')}: {e}")
        
        if idx < len(sites) - 1:
            time.sleep(3)

if __name__ == "__main__":
    main()
