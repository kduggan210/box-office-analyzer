import requests
import psycopg2
from bs4 import BeautifulSoup
import time
import random
import re
import os
from decimal import Decimal
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from dotenv import load_dotenv

load_dotenv()

TMDB_API_KEY = os.environ["TMDB_API_KEY"]

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5432)),
    "dbname": os.getenv("DB_NAME", "boxoffice_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.environ["DB_PASSWORD"],
}

session = requests.Session()
session.headers.update({
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
})

retry_strategy = Retry(
    total=3,
    connect=3,
    read=3,
    backoff_factor=1.5,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"],
)
adapter = HTTPAdapter(max_retries=retry_strategy)
session.mount("http://", adapter)
session.mount("https://", adapter)


def safe_get(url, params=None, retries=3):
    for attempt in range(retries):
        try:
            res = session.get(url, params=params, timeout=(5, 12))
            if res.status_code == 200:
                return res
        except (
            requests.exceptions.Timeout,
            requests.exceptions.ConnectionError,
            requests.exceptions.SSLError,
            requests.exceptions.ChunkedEncodingError,
            requests.exceptions.RequestException,
        ):
            pass

        time.sleep(2 + attempt)

    return None


DISTRIBUTOR_MAP = {
    "warner": "Warner Bros",
    "universal": "Universal",
    "disney": "Disney",
    "buenavista": "Disney",
    "paramount": "Paramount",
    "sony": "Sony",
    "columbia": "Sony",
    "screen gems": "Sony",
    "lionsgate": "Lionsgate",
    "summit": "Lionsgate",
    "fox": "20th Century",
    "20th century": "20th Century",
    "focus features": "Focus Features",
    "weinstein": "The Weinstein Company",
    "a24": "A24",
    "neon": "Neon",
}

def clean_distributor(name):
    if not name:
        return "Unknown"

    raw = name
    raw = raw.replace("See Full Company Information", " ")
    raw = re.sub(r"\bDomestic Opening\b.*$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\bEarliest Release Date\b.*$", "", raw, flags=re.IGNORECASE)
    raw = raw.strip()

    lowered = raw.lower()
    lowered = re.sub(r"\(.*?\)", "", lowered)
    lowered = re.sub(r"[^a-z0-9 ]", "", lowered)
    lowered = re.sub(r"\s+", " ", lowered).strip()

    for key, value in DISTRIBUTOR_MAP.items():
        if key in lowered:
            return value

    return raw.strip() if raw.strip() else "Unknown"


def extract_year(date):
    return int(date[:4]) if date else None

def estimate_marketing_budget(production_budget):
    production_budget = Decimal(production_budget)

    if production_budget < Decimal("20000000"):
        return production_budget * Decimal("0.40")
    elif production_budget < Decimal("80000000"):
        return production_budget * Decimal("0.55")
    else:
        return production_budget * Decimal("0.60")

def calculate_analysis(production_budget, marketing_budget, domestic_gross, international_gross, opening_weekend):
    production_budget = Decimal(production_budget)
    marketing_budget = Decimal(marketing_budget)
    domestic_gross = Decimal(domestic_gross)
    international_gross = Decimal(international_gross)
    opening_weekend = Decimal(opening_weekend)

    post_opening_domestic = domestic_gross - opening_weekend

    estimated_studio_revenue = (
        opening_weekend * Decimal("0.60")
        + post_opening_domestic * Decimal("0.50")
        + international_gross * Decimal("0.40")
    )

    total_cost = production_budget + marketing_budget
    estimated_profit = estimated_studio_revenue - total_cost
    roi = Decimal("0") if total_cost == 0 else estimated_profit / total_cost
    opening_ratio = Decimal("0") if domestic_gross == 0 else opening_weekend / domestic_gross

    if roi >= Decimal("0.30"):
        classification = "Hit"
    elif roi >= Decimal("0.10"):
        classification = "Moderate Success"
    elif roi >= Decimal("-0.10"):
        classification = "Break-Even"
    elif roi >= Decimal("-0.30"):
        classification = "Flop"
    else:
        classification = "Bomb"

    return {
        "roi": roi,
        "classification": classification,
        "opening_ratio": opening_ratio,
        "estimated_profit": estimated_profit,
    }

def parse_money_value(text):
    if not text:
        return None
    match = re.search(r"\$([\d,]+)", text)
    if not match:
        return None
    return int(match.group(1).replace(",", ""))

def normalize_space(text):
    return re.sub(r"\s+", " ", text or "").strip()


def get_random_tmdb_movie():
    year = random.randint(2000, 2025)

    url = "https://api.themoviedb.org/3/discover/movie"
    params = {
        "api_key": TMDB_API_KEY,
        "primary_release_year": year,
        "sort_by": "popularity.desc",
        "page": random.randint(1, 5),
    }

    res = safe_get(url, params=params)
    movies = res.json().get("results", []) if res else []

    if not movies:
        return None

    return random.choice(movies)

def get_tmdb_details(movie_id):
    base_url = f"https://api.themoviedb.org/3/movie/{movie_id}"

    res1 = safe_get(base_url, params={"api_key": TMDB_API_KEY})
    if not res1:
        return None

    details = res1.json()

    res2 = safe_get(f"{base_url}/credits", params={"api_key": TMDB_API_KEY})
    if res2:
        details["credits"] = res2.json()
    else:
        details["credits"] = {"cast": [], "crew": []}

    res3 = safe_get(f"{base_url}/external_ids", params={"api_key": TMDB_API_KEY})
    if res3:
        details["external_ids"] = res3.json()
    else:
        details["external_ids"] = {}

    return details


def get_bom_url(details, title):
    imdb_id = details.get("external_ids", {}).get("imdb_id")

    if imdb_id:
        return f"https://www.boxofficemojo.com/title/{imdb_id}/"

    query = re.sub(r"[^a-zA-Z0-9 ]", "", title).replace(" ", "+")
    url = f"https://www.boxofficemojo.com/search/?q={query}"

    res = safe_get(url)
    if not res:
        return None

    soup = BeautifulSoup(res.text, "lxml")

    for link in soup.find_all("a", href=True):
        href = link["href"]
        if "/title/tt" in href:
            if href.startswith("http"):
                return href
            return f"https://www.boxofficemojo.com{href}"

    return None

def extract_money_near_label_from_text(text, label):
    pattern = rf"{re.escape(label)}\s*\$([\d,]+)"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        return int(match.group(1).replace(",", ""))

    pattern = rf"{re.escape(label)}[^$]{{0,80}}\$([\d,]+)"
    match = re.search(pattern, text, re.IGNORECASE)
    if match:
        return int(match.group(1).replace(",", ""))

    return None

def extract_money_from_links(soup, label):
    target = label.lower().strip()

    for a in soup.find_all("a"):
        a_text = normalize_space(a.get_text(" ", strip=True)).lower()
        if a_text == target:
            parent_text = normalize_space(a.parent.get_text(" ", strip=True))
            value = parse_money_value(parent_text)
            if value is not None:
                return value

            next_td = a.find_parent("td")
            if next_td:
                sibling = next_td.find_next_sibling("td")
                if sibling:
                    value = parse_money_value(sibling.get_text(" ", strip=True))
                    if value is not None:
                        return value

    return None

def extract_money_from_table_rows(soup, label):
    target = label.lower().strip()

    for row in soup.find_all(["tr", "div"]):
        row_text = normalize_space(row.get_text(" ", strip=True))
        if not row_text:
            continue

        if target in row_text.lower():
            value = parse_money_value(row_text)
            if value is not None:
                return value

            children_text = []
            for child in row.find_all(["td", "span", "div", "a"], recursive=True):
                child_text = normalize_space(child.get_text(" ", strip=True))
                if child_text:
                    children_text.append(child_text)

            joined = " | ".join(children_text)
            value = parse_money_value(joined)
            if value is not None:
                return value

    return None

def extract_distributor(soup, text):
    patterns = [
        r"Distributor\s+(.+?)\s+See Full Company Information",
        r"Distributor\s+(.+?)\s+Domestic Opening",
        r"Distributor\s+(.+?)\s+Domestic",
        r"Distributor\s+(.+?)\s+Earliest Release Date",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            return match.group(1).strip()

    for row in soup.find_all(["tr", "div"]):
        row_text = normalize_space(row.get_text(" ", strip=True))
        if "distributor" in row_text.lower():
            cleaned = re.sub(r"^.*?Distributor\s+", "", row_text, flags=re.IGNORECASE)
            cleaned = re.sub(r"\s+See Full Company Information.*$", "", cleaned, flags=re.IGNORECASE)
            cleaned = re.sub(r"\s+Domestic Opening.*$", "", cleaned, flags=re.IGNORECASE)
            cleaned = re.sub(r"\s+Earliest Release Date.*$", "", cleaned, flags=re.IGNORECASE)
            cleaned = cleaned.strip()
            if cleaned:
                return cleaned

    return "Unknown"

def parse_bom_page(url):
    res = safe_get(url)
    if res is None or not res.text:
        return None

    soup = BeautifulSoup(res.text, "lxml")

    raw_lines = soup.get_text("\n", strip=True).splitlines()
    lines = [re.sub(r"\s+", " ", line).strip() for line in raw_lines if line.strip()]

    def parse_money_line(line):
        match = re.search(r"\$([\d,]+)", line)
        if match:
            return int(match.group(1).replace(",", ""))
        return None

    def value_after_line(label_startswith):
        label_startswith = label_startswith.lower()
        for i, line in enumerate(lines):
            if line.lower().startswith(label_startswith):
                same_line_value = parse_money_line(line)
                if same_line_value is not None:
                    return same_line_value

                for j in range(i + 1, min(i + 4, len(lines))):
                    value = parse_money_line(lines[j])
                    if value is not None:
                        return value
        return None

    def text_after_label(label_startswith):
        label_lower = label_startswith.lower()

        for i, line in enumerate(lines):
            current = line.lower()

            if current.startswith(label_lower):
                remainder = line[len(label_startswith):].strip()

                if remainder:
                    remainder = re.sub(
                        r"\s*See full company information.*$",
                        "",
                        remainder,
                        flags=re.IGNORECASE
                    ).strip()
                    if remainder:
                        return remainder

                for j in range(i + 1, min(i + 3, len(lines))):
                    next_line = re.sub(
                        r"\s*See full company information.*$",
                        "",
                        lines[j],
                        flags=re.IGNORECASE
                    ).strip()

                    if not next_line:
                        continue
                    if next_line.startswith("$"):
                        continue
                    if next_line.lower() in {
                        "summary details", "all releases", "performance",
                        "cast and crew", "all-time rankings", "related stories",
                        "similar movies"
                    }:
                        continue

                    return next_line

        return None

    domestic = value_after_line("Domestic")
    international = value_after_line("International")
    worldwide = value_after_line("Worldwide")
    opening = value_after_line("Domestic Opening")

    distributor = text_after_label("Domestic Distributor")
    if not distributor:
        distributor = "Unknown"

    if domestic is not None and worldwide is not None and worldwide < domestic:
        worldwide = None

    if domestic is not None and worldwide is not None:
        computed_international = worldwide - domestic
        if computed_international >= 0:
            if international is None or international == domestic or international > worldwide:
                international = computed_international

    if worldwide is None and domestic is not None and international is not None:
        worldwide = domestic + international

    if international is None:
        international = 0

    if opening is None and domestic is not None:
        opening = int(domestic * 0.25)

    return {
        "domestic": domestic,
        "international": international,
        "worldwide": worldwide,
        "opening": opening,
        "distributor": distributor,
    }


def get_or_create(cursor, table, id_col, name_col, value):
    if not value:
        return None

    cursor.execute(
        f"SELECT {id_col} FROM {table} WHERE LOWER({name_col}) = LOWER(%s)",
        (value,)
    )
    result = cursor.fetchone()

    if result:
        return result[0]

    cursor.execute(
        f"INSERT INTO {table} ({name_col}) VALUES (%s) RETURNING {id_col}",
        (value,)
    )
    return cursor.fetchone()[0]


def process_movie(movie_summary):
    details = get_tmdb_details(movie_summary["id"])
    if not details:
        return None

    title = details.get("title")
    year = extract_year(details.get("release_date"))

    if not title or not year or year > 2025:
        return None

    budget = details.get("budget", 0)
    if not budget:
        return None

    bom_url = get_bom_url(details, title)
    if not bom_url:
        return None

    try:
        financials = parse_bom_page(bom_url)
    except Exception:
        return None

    if not financials:
        return None

    domestic = financials.get("domestic")
    international = financials.get("international")
    worldwide = financials.get("worldwide")
    opening = financials.get("opening")

    if domestic is None:
        return None

    if international is None:
        international = 0

    if worldwide is None:
        worldwide = domestic + international

    if opening is None:
        opening = int(domestic * 0.25) if domestic else 0

    cast = details.get("credits", {}).get("cast", [])
    actor = cast[0]["name"] if cast else "Unknown"

    crew = details.get("credits", {}).get("crew", [])
    director = next((c["name"] for c in crew if c.get("job") == "Director"), "Unknown")

    genres = [g["name"] for g in details.get("genres", []) if g.get("name")]

    marketing = estimate_marketing_budget(budget)

    return {
        "title": title,
        "year": year,
        "budget": Decimal(budget),
        "marketing": marketing,
        "studio": clean_distributor(financials.get("distributor")),
        "distributor_raw": financials.get("distributor"),
        "actor": actor,
        "director": director,
        "genres": genres,
        "financials": {
            "domestic": Decimal(domestic),
            "international": Decimal(international),
            "worldwide": Decimal(worldwide),
            "opening": Decimal(opening),
        },
    }


def run_import(target_successes=50, max_attempts=1000):
    conn = psycopg2.connect(**DB_CONFIG)
    cursor = conn.cursor()

    attempts = 0
    successes = 0
    skipped = 0
    errors = 0

    print(f"Starting import until {target_successes} successful imports...")

    try:
        while successes < target_successes and attempts < max_attempts:
            attempts += 1

            movie_summary = get_random_tmdb_movie()
            if not movie_summary:
                skipped += 1
                continue

            try:
                data = process_movie(movie_summary)
                if not data:
                    skipped += 1
                    continue

                studio_id = get_or_create(cursor, "studio", "studioid", "studio_name", data["studio"])
                actor_id = get_or_create(cursor, "actor", "actorid", "actor_name", data["actor"])
                director_id = get_or_create(cursor, "director", "directorid", "director_name", data["director"])

                cursor.execute(
                    "SELECT movieid FROM movie WHERE title = %s AND release_year = %s",
                    (data["title"], data["year"])
                )
                existing = cursor.fetchone()

                if existing:
                    movie_id = existing[0]
                    cursor.execute(
                        """
                        UPDATE movie
                        SET actorid = %s,
                            directorid = %s,
                            studioid = %s,
                            distributor_raw = %s
                        WHERE movieid = %s
                        """,
                        (actor_id, director_id, studio_id, data["distributor_raw"], movie_id)
                    )
                else:
                    cursor.execute(
                        """
                        INSERT INTO movie (title, release_year, actorid, directorid, studioid, distributor_raw)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        RETURNING movieid
                        """,
                        (
                            data["title"],
                            data["year"],
                            actor_id,
                            director_id,
                            studio_id,
                            data["distributor_raw"],
                        )
                    )
                    movie_id = cursor.fetchone()[0]

                for genre_name in data["genres"]:
                    genre_id = get_or_create(cursor, "genres", "genreid", "genre_name", genre_name)
                    cursor.execute(
                        """
                        INSERT INTO moviesgenres (movieid, genreid)
                        VALUES (%s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (movie_id, genre_id)
                    )

                f = data["financials"]

                analysis = calculate_analysis(
                    data["budget"],
                    data["marketing"],
                    f["domestic"],
                    f["international"],
                    f["opening"],
                )

                cursor.execute(
                    """
                    INSERT INTO financial
                    (
                        movieid,
                        production_budget,
                        marketing_budget,
                        domestic_gross,
                        international_gross,
                        opening_weekend
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (movieid) DO UPDATE SET
                        production_budget = EXCLUDED.production_budget,
                        marketing_budget = EXCLUDED.marketing_budget,
                        domestic_gross = EXCLUDED.domestic_gross,
                        international_gross = EXCLUDED.international_gross,
                        opening_weekend = EXCLUDED.opening_weekend
                    """,
                    (
                        movie_id,
                        data["budget"],
                        data["marketing"],
                        f["domestic"],
                        f["international"],
                        f["opening"],
                    )
                )

                cursor.execute(
                    """
                    INSERT INTO analysis
                    (movieid, roi, classification, opening_ratio, estimated_profit)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (movieid) DO UPDATE SET
                        roi = EXCLUDED.roi,
                        classification = EXCLUDED.classification,
                        opening_ratio = EXCLUDED.opening_ratio,
                        estimated_profit = EXCLUDED.estimated_profit
                    """,
                    (
                        movie_id,
                        analysis["roi"],
                        analysis["classification"],
                        analysis["opening_ratio"],
                        analysis["estimated_profit"],
                    )
                )

                conn.commit()
                successes += 1

                print(
                    f"[{successes}/{target_successes}] Imported: {data['title']} ({data['year']}) | "
                    f"Domestic={f['domestic']} International={f['international']} Worldwide={f['worldwide']}"
                )

                time.sleep(0.2)

            except Exception as e:
                conn.rollback()
                errors += 1
                print(f"Error importing movie: {e}")

    finally:
        cursor.close()
        conn.close()

    print("Import complete.")
    print(f"Attempts: {attempts}")
    print(f"Successful imports: {successes}")
    print(f"Skipped: {skipped}")
    print(f"Errors: {errors}")

    if successes < target_successes:
        print(f"Stopped before reaching target. Increase max_attempts if needed.")


if __name__ == "__main__":
    run_import(target_successes=250, max_attempts=3000)