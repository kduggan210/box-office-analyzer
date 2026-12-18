from flask import Flask, request, redirect, url_for, render_template_string, flash
import re
import psycopg2
import joblib
import numpy as np
import pandas as pd
import os
from difflib import get_close_matches
from psycopg2.extras import RealDictCursor
from decimal import Decimal, InvalidOperation
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ["FLASK_SECRET_KEY"]

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5432)),
    "dbname": os.getenv("DB_NAME", "boxoffice_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.environ["DB_PASSWORD"],
}


def get_connection():
    return psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)

def normalize_name(name):
    if not name:
        return ""
    name = str(name).strip().lower()
    name = re.sub(r"[^a-z0-9\s]", "", name)
    name = re.sub(r"\s+", " ", name)
    return name

def lookup_person_stats(name, lookup_dict, cutoff=0.88):
    normalized = normalize_name(name)

    if normalized in lookup_dict:
        return lookup_dict[normalized]

    matches = get_close_matches(normalized, list(lookup_dict.keys()), n=1, cutoff=cutoff)
    if matches:
        return lookup_dict[matches[0]]

    return (0, 0.0)

def parse_decimal(value, field_name):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError(f"Invalid value for {field_name}.")


def validate_movie_input(
    title,
    release_year,
    actor_name,
    director_name,
    studio_name,
    genre_names,
    production_budget,
    domestic_gross,
    international_gross,
    opening_weekend,
):
    if not title:
        raise ValueError("Title is required.")
    if not actor_name:
        raise ValueError("Lead actor is required.")
    if not director_name:
        raise ValueError("Director is required.")
    if not studio_name:
        raise ValueError("Distributor is required.")
    if not genre_names:
        raise ValueError("At least one genre is required.")
    if release_year < 1888:
        raise ValueError("Release year must be 1888 or later.")

    if production_budget < 0:
        raise ValueError("Production budget cannot be negative.")
    if domestic_gross < 0:
        raise ValueError("Domestic gross cannot be negative.")
    if international_gross < 0:
        raise ValueError("International gross cannot be negative.")
    if opening_weekend < 0:
        raise ValueError("Opening weekend cannot be negative.")
    if opening_weekend > domestic_gross:
        raise ValueError("Opening weekend cannot be greater than domestic gross.")


def validate_financial_only(production_budget, domestic_gross, international_gross, opening_weekend):
    if production_budget < 0:
        raise ValueError("Production budget cannot be negative.")
    if domestic_gross < 0:
        raise ValueError("Domestic gross cannot be negative.")
    if international_gross < 0:
        raise ValueError("International gross cannot be negative.")
    if opening_weekend < 0:
        raise ValueError("Opening weekend cannot be negative.")
    if opening_weekend > domestic_gross:
        raise ValueError("Opening weekend cannot be greater than domestic gross.")


def estimate_marketing_budget(production_budget):
    production_budget = Decimal(production_budget)

    if production_budget < Decimal("20000000"):
        multiplier = Decimal("0.4")
    elif production_budget < Decimal("80000000"):
        multiplier = Decimal("0.55")
    else:
        multiplier = Decimal("0.60")

    return round(production_budget * multiplier, 2)


def apply_budget_guardrails(class_probs, production_budget, marketing_budget):
    """
    Adjust model probabilities for unrealistic or extreme budget scenarios.
    Returns (adjusted_probs, override_reason or None)
    """
    probs = dict(class_probs)
    override_reason = None

    if production_budget >= 750_000_000:  
        return (
            {"Flop": 0.995, "Neutral": 0.005, "Hit": 0.0},
            "Production budget is far beyond any realistic film range."
        )

    if production_budget >= 500_000_000:
        probs["Hit"] *= 0.25
        probs["Neutral"] *= 1.10
        probs["Flop"] *= 2.50
        override_reason = "Extremely high production budget increases downside risk significantly."

    elif production_budget >= 300_000_000:
        probs["Hit"] *= 0.60
        probs["Neutral"] *= 1.05
        probs["Flop"] *= 1.60
        override_reason = "Very high production budget increases break-even pressure."

    if production_budget > 0:
        ratio = marketing_budget / production_budget

        if production_budget >= 100_000_000 and ratio < 0.10:
            probs["Hit"] *= 0.75
            probs["Flop"] *= 1.30
            override_reason = (
                "Marketing budget is unusually low relative to production budget, reducing confidence in a hit."
            )

    total = sum(probs.values())
    if total > 0:
        probs = {k: v / total for k, v in probs.items()}

    return probs, override_reason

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
        "roi": round(roi, 4),
        "classification": classification,
        "opening_ratio": round(opening_ratio, 4),
        "estimated_profit": round(estimated_profit, 2),
    }

def normalize_genre_name(genre):
    g = genre.strip().lower()

    aliases = {
        "sci-fi": "science fiction",
        "sci fi": "science fiction",
        "scifi": "science fiction",
        "rom-com": "romance",
        "romcom": "romance",
        "suspense": "thriller",
        "kids": "family",
    }

    return aliases.get(g, g)

def build_features(
    production_budget,
    marketing_budget,
    opening_ratio,
    genres,
    studio_name,
    actor_name,
    director_name,
    experience_lookup,
):
    actor_films, _ = lookup_person_stats(actor_name, experience_lookup["actor"])
    director_films, _ = lookup_person_stats(director_name, experience_lookup["director"])

    production_budget = float(production_budget)
    marketing_budget = float(marketing_budget)
    genres_normalized = {
        normalize_genre_name(g)
        for g in genres
        if g and g.strip()
    }

    marketing_to_production_ratio = (
        marketing_budget / production_budget if production_budget > 0 else 0.0
    )
    marketing_to_production_ratio = max(0.0, min(marketing_to_production_ratio, 5.0))

    row = {
        "log_production_budget": np.log1p(production_budget),
        "log_marketing_budget": np.log1p(marketing_budget),
        "marketing_to_production_ratio": marketing_to_production_ratio,
        "is_micro_budget": 1 if production_budget < 10_000_000 else 0,
        "is_low_budget": 1 if 10_000_000 <= production_budget < 40_000_000 else 0,
        "is_mid_budget": 1 if 40_000_000 <= production_budget < 100_000_000 else 0,
        "is_major_budget": 1 if 100_000_000 <= production_budget < 200_000_000 else 0,
        "is_blockbuster_budget": 1 if 200_000_000 <= production_budget < 300_000_000 else 0,
        "is_extreme_budget": 1 if production_budget >= 300_000_000 else 0,
        "opening_to_budget_ratio": float(opening_ratio),
        "has_opening_signal": 1,
        "actor_log_films": np.log1p(actor_films),
        "director_log_films": np.log1p(director_films),
        "is_established_actor": 1 if actor_films >= 5 else 0,
        "is_established_director": 1 if director_films >= 4 else 0,
        "studio_name": studio_name.strip() if studio_name and studio_name.strip() else "Unknown",
    }

    for g in GENRES:
        row[f"genre_{g}"] = 1 if g.lower() in genres_normalized else 0

    return row


def load_experience_lookup():
    conn = psycopg2.connect(**DB_CONFIG, cursor_factory=RealDictCursor)
    cur = conn.cursor()

    cur.execute("""
        SELECT actor_name, COUNT(*) AS films
        FROM movie m
        JOIN actor ac ON m.actorid = ac.actorid
        GROUP BY actor_name
    """)
    actors = {}
    for r in cur.fetchall():
        name = normalize_name(r["actor_name"])
        films = int(r["films"] or 0)
        actors[name] = (films, 0.0)

    cur.execute("""
        SELECT director_name, COUNT(*) AS films
        FROM movie m
        JOIN director d ON m.directorid = d.directorid
        GROUP BY director_name
    """)
    directors = {}
    for r in cur.fetchall():
        name = normalize_name(r["director_name"])
        films = int(r["films"] or 0)
        directors[name] = (films, 0.0)

    conn.close()
    return {"actor": actors, "director": directors}

ROI_CLASS_STATS = {
    "Flop":    {"mid": -0.35, "low": -0.70, "high": -0.10},
    "Neutral": {"mid":  0.12, "low": -0.05, "high":  0.30},
    "Hit":     {"mid":  0.85, "low":  0.35, "high":  1.40},
}

def expected_roi_value(class_probs):
    value = 0.0
    for cls, prob in class_probs.items():
        value += prob * ROI_CLASS_STATS[cls]["mid"]
    return round(value * 100, 1)

def likely_roi_band(class_probs):
    low = 0.0
    high = 0.0
    for cls, prob in class_probs.items():
        low += prob * ROI_CLASS_STATS[cls]["low"]
        high += prob * ROI_CLASS_STATS[cls]["high"]
    return round(low * 100, 1), round(high * 100, 1)

def get_roi_outlook_label(expected_roi):
    if expected_roi >= 40:
        return "Strong Positive ROI Outlook"
    elif expected_roi >= 15:
        return "Positive ROI Outlook"
    elif expected_roi >= 0:
        return "Mixed but Positive ROI Outlook"
    elif expected_roi >= -15:
        return "Mixed / Break-Even ROI Outlook"
    elif expected_roi >= -35:
        return "Negative ROI Risk"
    else:
        return "High Negative ROI Risk"

def get_prediction_text(prediction, top_probability):
    if top_probability >= 0.75:
        return f"Very Likely {prediction}"
    elif top_probability >= 0.62:
        return f"Likely {prediction}"
    elif top_probability >= 0.50:
        return f"Lean {prediction}"
    else:
        return f"Too Close to Call ({prediction} leads)"
    

def get_or_create_id(conn, table_name, id_column, name_column, name_value):
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {id_column} FROM {table_name} WHERE {name_column} = %s",
            (name_value,),
        )
        existing = cur.fetchone()
        if existing:
            return existing[id_column]

        cur.execute(
            f"INSERT INTO {table_name} ({name_column}) VALUES (%s) RETURNING {id_column}",
            (name_value,),
        )
        created = cur.fetchone()
        return created[id_column]


@app.template_filter("money")
def format_money(value):
    if value is None or value == "":
        return ""
    try:
        return f"${Decimal(value):,.0f}"
    except (InvalidOperation, ValueError, TypeError):
        return value


@app.template_filter("pct")
def format_percent(value):
    if value is None or value == "":
        return ""
    try:
        return f"{Decimal(value) * Decimal('100'):.2f}%"
    except (InvalidOperation, ValueError, TypeError):
        return value
    

MODEL = joblib.load("model.joblib")

OPENING_STRENGTH_MAP = {
    "very_weak": Decimal("0.15"),   
    "weak": Decimal("0.25"),
    "average": Decimal("0.4"),
    "strong": Decimal("0.6"),
    "breakout": Decimal("0.7"),
}

GENRES = [
    "Action","Fantasy","Adventure","Drama","War","Science Fiction",
    "Crime","Thriller","Comedy","Romance","Family","Animation",
    "Horror","Mystery","Music","History","Western"
]


ROI_RANGES = {
    "Flop": (-1.0, 0.0),
    "Neutral": (0.0, 0.5),
    "Hit": (0.5, 2.0),
}


BASE_FLASH_BLOCK = """
{% with messages = get_flashed_messages(with_categories=true) %}
  {% if messages %}
    {% for category, message in messages %}
      <div class="flash flash-{{ category }}">{{ message }}</div>
    {% endfor %}
  {% endif %}
{% endwith %}
"""


HOME_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Box Office Analyzer</title>
    <style>
        :root {
            --bg: #f6f8fb;
            --card: #ffffff;
            --text: #1f2937;
            --muted: #6b7280;
            --border: #e5e7eb;
            --accent: #1d4ed8;
            --accent-soft: #dbeafe;
            --danger: #991b1b;
            --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff;
            --success-border: #a5f3fc;
            --success-text: #155e75;
            --error-bg: #fef2f2;
            --error-border: #fecaca;
            --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 1700px; margin: 0 auto; padding: 32px 24px 48px; }
        .hero {
            background: linear-gradient(135deg, #0f172a, #1d4ed8);
            color: white;
            border-radius: 20px;
            padding: 28px 32px;
            box-shadow: var(--shadow);
            margin-bottom: 24px;
        }
        .hero h1 { margin: 0 0 8px; font-size: 2rem; }
        .hero p { margin: 0; color: rgba(255,255,255,0.88); }
        .toolbar {
            display: flex;
            gap: 12px;
            margin: 20px 0 24px;
            flex-wrap: wrap;
            align-items: center;
        }
        .btn, .btn-secondary, .btn-danger {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            border: none;
            border-radius: 10px;
            padding: 10px 16px;
            text-decoration: none;
            font-weight: bold;
            cursor: pointer;
            line-height: 1;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary { background: white; color: var(--text); border: 1px solid var(--border); }
        .btn-danger { background: #fee2e2; color: var(--danger); }
        .flash {
            padding: 12px 14px;
            border-radius: 12px;
            margin-bottom: 16px;
            border: 1px solid;
        }
        .flash-success {
            background: var(--success-bg);
            border-color: var(--success-border);
            color: var(--success-text);
        }
        .flash-error {
            background: var(--error-bg);
            border-color: var(--error-border);
            color: var(--error-text);
        }
        .card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 18px;
            box-shadow: var(--shadow);
            overflow: hidden;
        }
        .card-header {
            padding: 18px 22px;
            border-bottom: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .card-header h2 { margin: 0; font-size: 1.2rem; }
        .muted { color: var(--muted); font-size: 0.95rem; }
        .table-wrap {
            width: 100%;
            overflow-x: auto;
        }
        table {
            table-layout: fixed;
            width: 100%;
            border-collapse: collapse;
            min-width: 1450px;
        }
        th, td {
            padding: 16px 18px;
            border-bottom: 1px solid var(--border);
            text-align: left;
            vertical-align: middle;
        }
        th {
            background: #f8fafc;
            color: var(--muted);
            font-size: 0.85rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            white-space: nowrap;
        }
        th a {
            display: inline-block;
            width: 100%;
            color: inherit;
            text-decoration: none;
        }
        th a:hover {
            text-decoration: underline;
        }
        
        tr:hover td { background: #fafcff; }
        .actions-cell {
            display: flex;
            gap: 8px;
            flex-wrap: wrap;
        }
        .pill {
            display: inline-block;
            padding: 6px 10px;
            border-radius: 999px;
            background: var(--accent-soft);
            color: var(--accent);
            font-size: 0.85rem;
            font-weight: bold;
        }
        .movie-link {
            color: var(--accent);
            text-decoration: none;
            font-weight: bold;
        }
        .movie-link:hover {
            text-decoration: underline;
        }
        form.inline { display: inline; margin: 0; }
        .empty-state { padding: 24px; color: var(--muted); }

        .col-title {
            min-width: 180px;
            max-width: 240px;
            white-space: normal;
            word-break: break-word;
        }
        .col-person {
            min-width: 130px;
            white-space: normal;
        }
        .col-studio {
            min-width: 140px;
            white-space: normal;
        }
        .col-genres {
            min-width: 170px;
            max-width: 240px;
            white-space: normal;
            word-break: break-word;
        }
        .col-money {
            min-width: 150px;
            white-space: nowrap;
            padding-right: 22px;
        }
        .col-roi {
            min-width: 90px;
            white-space: nowrap;
        }
        .col-class {
            min-width: 140px;
            white-space: nowrap;
        }
        .col-actions {
            min-width: 170px;
            white-space: nowrap;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="hero">
            <h1>Movie Box Office Analyzer</h1>
        </div>

        """ + BASE_FLASH_BLOCK + """
        <div class="toolbar">
            <a class="btn" href="{{ url_for('add_movie') }}">Add Movie</a>
            <a class="btn-secondary" href="{{ url_for('search_movies') }}">Search Movies</a>
            <a class="btn-secondary" href="{{ url_for('financial_insights') }}">Financial Insights</a>
            <a class="btn-secondary" href="{{ url_for('predict') }}">Predict Movie</a>
        </div>

        <div class="card">
            <div class="card-header">
                <div>
                    <h2>All Movies</h2>
                    <div class="muted">Current movie records with financial analysis and theatrical classifications.</div>
                </div>
                <span class="pill">{{ movies|length }} total</span>
            </div>

            {% if movies %}
            <div class="table-wrap">
                <table>
                    <tr>
                        <th>
                            <a href="{{ url_for('home', sort='title', order=get_next_order('title')) }}">
                                Title
                                {% if sort == 'title' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='release_year', order=get_next_order('release_year')) }}">
                                Year
                                {% if sort == 'release_year' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='actor_name', order=get_next_order('actor_name')) }}">
                                Actor
                                {% if sort == 'actor_name' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='director_name', order=get_next_order('director_name')) }}">
                                Director
                                {% if sort == 'director_name' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='studio_name', order=get_next_order('studio_name')) }}">
                                Distributor
                                {% if sort == 'studio_name' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            Genres
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='production_budget', order=get_next_order('production_budget')) }}">
                                Budget
                                {% if sort == 'production_budget' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            <a href="{{ url_for('home', sort='worldwide_gross', order=get_next_order('worldwide_gross')) }}">
                                Worldwide
                                {% if sort == 'worldwide_gross' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>

                        <th>
                            <a href="{{ url_for('home', sort='roi', order=get_next_order('roi')) }}">
                                ROI
                                {% if sort == 'roi' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                        <th>
                            Classification
                        </th>
                        <th>
                            Actions
                        </th>
                    </tr>
                    {% for movie in movies %}
                    <tr>
                        <td class="col-title">
                            <a class="movie-link" href="{{ url_for('movie_detail', movie_id=movie.movieid) }}">
                                <strong>{{ movie.title }}</strong>
                            </a>
                        </td>
                        <td>{{ movie.release_year }}</td>
                        <td class="col-person">{{ movie.actor_name or '' }}</td>
                        <td class="col-person">{{ movie.director_name or '' }}</td>
                        <td class="col-studio">{{ movie.studio_name or '' }}</td>
                        <td class="col-genres">{{ movie.genres or '' }}</td>
                        <td class="col-money">{{ movie.production_budget|money }}</td>
                        <td class="col-money">{{ movie.worldwide_gross|money }}</td>
                        <td class="col-roi">{{ movie.roi|pct }}</td>
                        <td class="col-class"><span class="pill">{{ movie.classification or '' }}</span></td>
                        <td class="col-actions">
                            <div class="actions-cell">
                                <a class="btn-secondary" href="{{ url_for('edit_financials', movie_id=movie.movieid) }}">Edit</a>
                                <form class="inline" method="post" action="{{ url_for('delete_movie', movie_id=movie.movieid) }}">
                                    <button class="btn-danger" type="submit" onclick="return confirm('Delete this movie?')">Delete</button>
                                </form>
                            </div>
                        </td>
                    </tr>
                    {% endfor %}
                </table>
            </div>
            {% else %}
            <div class="empty-state">No movies have been added yet.</div>
            {% endif %}
        </div>
    </div>
</body>
</html>
"""


ADD_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Add Movie</title>
    <style>
        :root {
            --bg: #f6f8fb; --card: #ffffff; --text: #1f2937; --muted: #6b7280;
            --border: #e5e7eb; --accent: #1d4ed8; --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff; --success-border: #a5f3fc; --success-text: #155e75;
            --error-bg: #fef2f2; --error-border: #fecaca; --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 1100px; margin: 0 auto; padding: 32px 20px 48px; }
        .card { background: var(--card); border: 1px solid var(--border); border-radius: 20px; box-shadow: var(--shadow); overflow: hidden; }
        .header { padding: 24px 28px; background: linear-gradient(135deg, #0f172a, #1d4ed8); color: white; }
        .header h1 { margin: 0 0 6px; }
        .header p { margin: 0; color: rgba(255,255,255,0.88); }
        .content { padding: 24px 28px 30px; }
        .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; }
        label { display: block; margin-bottom: 6px; font-weight: bold; }
        input {
            width: 100%; padding: 11px 12px; border: 1px solid var(--border);
            border-radius: 10px; margin-bottom: 16px; background: white;
        }
        .section-title { margin: 0 0 16px; font-size: 1rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }
        .actions { display: flex; gap: 12px; margin-top: 10px; }
        .btn, .btn-secondary {
            border: none; border-radius: 10px; padding: 11px 16px;
            text-decoration: none; font-weight: bold; cursor: pointer;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary { background: white; color: var(--text); border: 1px solid var(--border); }
        .muted { color: var(--muted); font-size: 0.9rem; margin-top: -8px; margin-bottom: 16px; }
        .flash {
            padding: 12px 14px; border-radius: 12px; margin-bottom: 16px;
            border: 1px solid;
        }
        .flash-success {
            background: var(--success-bg); border-color: var(--success-border); color: var(--success-text);
        }
        .flash-error {
            background: var(--error-bg); border-color: var(--error-border); color: var(--error-text);
        }
        @media (max-width: 800px) {
            .grid { grid-template-columns: 1fr; }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="card">
            <div class="header">
                <h1>Add Movie</h1>
                <p>Enter movie metadata and theatrical financial information to automatically calculate ROI and classification.</p>
            </div>
            <div class="content">
                """ + BASE_FLASH_BLOCK + """
                <form method="post">
                    <div class="grid">
                        <div>
                            <h2 class="section-title">Movie Details</h2>
                            <label>Title</label>
                            <input name="title" required value="{{ form_data.title or '' }}">

                            <label>Release Year</label>
                            <input name="release_year" type="number" required value="{{ form_data.release_year or '' }}">

                            <label>Lead Actor</label>
                            <input name="actor_name" required value="{{ form_data.actor_name or '' }}">

                            <label>Director</label>
                            <input name="director_name" required value="{{ form_data.director_name or '' }}">

                            <label>Distributor</label>
                            <input name="studio_name" required value="{{ form_data.studio_name or '' }}">

                            <label>Genres</label>
                            <input name="genres" required value="{{ form_data.genres or '' }}">
                            <div class="muted">Enter one or more genres separated by commas, such as Drama, Thriller</div>
                        </div>
                        <div>
                            <h2 class="section-title">Financial Inputs</h2>
                            <label>Production Budget</label>
                            <input name="production_budget" type="number" step="0.01" required value="{{ form_data.production_budget or '' }}">
                            <div class="muted">Marketing budget is automatically estimated from production budget using tiered multipliers.</div>

                            <label>Opening Weekend</label>
                            <input name="opening_weekend" type="number" step="0.01" required value="{{ form_data.opening_weekend or '' }}">

                            <label>Domestic Gross</label>
                            <input name="domestic_gross" type="number" step="0.01" required value="{{ form_data.domestic_gross or '' }}">

                            <label>International Gross</label>
                            <input name="international_gross" type="number" step="0.01" required value="{{ form_data.international_gross or '' }}">
                        </div>
                    </div>
                    <div class="actions">
                        <button class="btn" type="submit">Save Movie</button>
                        <a class="btn-secondary" href="{{ url_for('home') }}">Back</a>
                    </div>
                </form>
            </div>
        </div>
    </div>
</body>
</html>
"""


SEARCH_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Search Movies</title>
    <style>
        :root {
            --bg: #f6f8fb; --card: #ffffff; --text: #1f2937; --muted: #6b7280;
            --border: #e5e7eb; --accent: #1d4ed8; --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff; --success-border: #a5f3fc; --success-text: #155e75;
            --error-bg: #fef2f2; --error-border: #fecaca; --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 1700px; margin: 0 auto; padding: 32px 20px 48px; }
        .card { background: var(--card); border: 1px solid var(--border); border-radius: 20px; box-shadow: var(--shadow); overflow: hidden; }
        .header { padding: 24px 28px; border-bottom: 1px solid var(--border); }
        .header h1 { margin: 0 0 6px; }
        .header p { margin: 0; color: var(--muted); }
        .content { padding: 24px 28px 30px; }
        .searchbar { display: flex; gap: 12px; margin-bottom: 20px; flex-wrap: wrap; }
        input {
            flex: 1; min-width: 280px;
            padding: 12px 14px;
            border: 1px solid var(--border);
            border-radius: 12px;
        }
        .btn, .btn-secondary {
            border: none;
            border-radius: 10px;
            padding: 11px 16px;
            text-decoration: none;
            font-weight: bold;
            cursor: pointer;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary { background: white; color: var(--text); border: 1px solid var(--border); }

        .movie-link {
            color: var(--accent);
            text-decoration: none;
            font-weight: bold;
        }
        .movie-link:hover {
            text-decoration: underline;
        }

        table {
            width: 100%;
            border-collapse: collapse;
        }

        th, td {
            padding: 14px 16px;
            border-bottom: 1px solid var(--border);
            text-align: left;
            vertical-align: middle;
        }

        th {
            background: #f8fafc;
            color: var(--muted);
            text-transform: uppercase;
            font-size: 0.85rem;
            white-space: nowrap;
        }

        th a {
            display: inline-block;
            width: 100%;
            color: inherit;
            text-decoration: none;
        }

        th a:hover {
            text-decoration: underline;
        }

        .flash {
            padding: 12px 14px;
            border-radius: 12px;
            margin-bottom: 16px;
            border: 1px solid;
        }

        .flash-success {
            background: var(--success-bg);
            border-color: var(--success-border);
            color: var(--success-text);
        }

        .flash-error {
            background: var(--error-bg);
            border-color: var(--error-border);
            color: var(--error-text);
        }

        .empty-state {
            padding: 18px 0 0;
            color: var(--muted);
        }
    </style>
</head>

<body>
<div class="container">
    <div class="card">
        <div class="header">
            <h1>Search Movies</h1>
            <p>Search by title, actor, director, distributor, genre, or release year.</p>
        </div>

        <div class="content">
            """ + BASE_FLASH_BLOCK + """

            <form method="get" class="searchbar">
                <input name="q" value="{{ q }}" placeholder="Try: Oppenheimer, Cillian Murphy, Nolan, Universal, Drama, 2023">
                <button class="btn" type="submit">Search</button>
                <a class="btn-secondary" href="{{ url_for('home') }}">Back</a>
            </form>

            {% if q and rows %}
            <table>
                <tr>
                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='title', order=get_next_order('title')) }}">
                            Title
                            {% if sort == 'title' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='release_year', order=get_next_order('release_year')) }}">
                            Year
                            {% if sort == 'release_year' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='actor_name', order=get_next_order('actor_name')) }}">
                            Actor
                            {% if sort == 'actor_name' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='director_name', order=get_next_order('director_name')) }}">
                            Director
                            {% if sort == 'director_name' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='studio_name', order=get_next_order('studio_name')) }}">
                            Distributor
                            {% if sort == 'studio_name' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='worldwide_gross', order=get_next_order('worldwide_gross')) }}">
                            Worldwide Gross
                            {% if sort == 'worldwide_gross' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        <a href="{{ url_for('search_movies', q=q, sort='roi', order=get_next_order('roi')) }}">
                            ROI
                            {% if sort == 'roi' %}
                                {{ '▲' if order == 'asc' else '▼' }}
                            {% endif %}
                        </a>
                    </th>

                    <th>
                        Class
                    </th>
                </tr>

                {% for row in rows %}
                <tr>
                    <td>
                        <a class="movie-link" href="{{ url_for('movie_detail', movie_id=row.movieid) }}">
                            <strong>{{ row.title }}</strong>
                        </a>
                    </td>
                    <td>{{ row.release_year }}</td>
                    <td>{{ row.actor_name or '' }}</td>
                    <td>{{ row.director_name or '' }}</td>
                    <td>{{ row.studio_name or '' }}</td>
                    <td>
                        {% if row.worldwide_gross %}
                            ${{ "{:,.0f}".format(row.worldwide_gross) }}
                        {% else %}
                            N/A
                        {% endif %}
                    </td>
                    <td>{{ row.roi|pct }}</td>
                    <td>{{ row.classification or '' }}</td>
                </tr>
                {% endfor %}
            </table>

            {% elif q %}
            <div class="empty-state">No matching movies found.</div>
            {% endif %}

        </div>
    </div>
</div>
</body>
</html>
"""


EDIT_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Edit Financials</title>
    <style>
        :root {
            --bg: #f6f8fb; --card: #ffffff; --text: #1f2937; --muted: #6b7280;
            --border: #e5e7eb; --accent: #1d4ed8; --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff; --success-border: #a5f3fc; --success-text: #155e75;
            --error-bg: #fef2f2; --error-border: #fecaca; --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 760px; margin: 0 auto; padding: 32px 20px 48px; }
        .card { background: var(--card); border: 1px solid var(--border); border-radius: 20px; box-shadow: var(--shadow); overflow: hidden; }
        .header { padding: 24px 28px; background: linear-gradient(135deg, #0f172a, #1d4ed8); color: white; }
        .header h1 { margin: 0 0 6px; }
        .content { padding: 24px 28px 30px; }
        label { display: block; margin-bottom: 6px; font-weight: bold; }
        input { width: 100%; padding: 11px 12px; border: 1px solid var(--border); border-radius: 10px; margin-bottom: 16px; }
        .muted { color: var(--muted); font-size: 0.9rem; margin-top: -8px; margin-bottom: 16px; }
        .actions { display: flex; gap: 12px; margin-top: 10px; }
        .btn, .btn-secondary {
            border: none; border-radius: 10px; padding: 11px 16px;
            text-decoration: none; font-weight: bold; cursor: pointer;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary { background: white; color: var(--text); border: 1px solid var(--border); }
        .flash {
            padding: 12px 14px; border-radius: 12px; margin-bottom: 16px;
            border: 1px solid;
        }
        .flash-success {
            background: var(--success-bg); border-color: var(--success-border); color: var(--success-text);
        }
        .flash-error {
            background: var(--error-bg); border-color: var(--error-border); color: var(--error-text);
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="card">
            <div class="header">
                <h1>Edit Financials</h1>
                <div>Updating theatrical data for <strong>{{ movie.title }}</strong></div>
            </div>
            <div class="content">
                """ + BASE_FLASH_BLOCK + """
                <form method="post">
                    <label>Production Budget</label>
                    <input name="production_budget" type="number" step="0.01" value="{{ financials.production_budget }}" required>
                    <div class="muted">Marketing budget will be automatically recalculated when you save.</div>

                    <label>Opening Weekend</label>
                    <input name="opening_weekend" type="number" step="0.01" value="{{ financials.opening_weekend }}" required>

                    <label>Domestic Gross</label>
                    <input name="domestic_gross" type="number" step="0.01" value="{{ financials.domestic_gross }}" required>

                    <label>International Gross</label>
                    <input name="international_gross" type="number" step="0.01" value="{{ financials.international_gross }}" required>

                    <div class="actions">
                        <button class="btn" type="submit">Update Financials</button>
                        <a class="btn-secondary" href="{{ url_for('movie_detail', movie_id=movie.movieid) }}">Back</a>
                    </div>
                </form>
            </div>
        </div>
    </div>
</body>
</html>
"""


FINANCIAL_INSIGHTS_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Financial Insights</title>
    <style>
        :root {
            --bg: #f6f8fb; --card: #ffffff; --text: #1f2937; --muted: #6b7280;
            --border: #e5e7eb; --accent: #1d4ed8; --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff; --success-border: #a5f3fc; --success-text: #155e75;
            --error-bg: #fef2f2; --error-border: #fecaca; --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 1700px; margin: 0 auto; padding: 32px 20px 48px; }
        .card { background: var(--card); border: 1px solid var(--border); border-radius: 20px; box-shadow: var(--shadow); overflow: hidden; }
        .header {
            padding: 24px 28px; border-bottom: 1px solid var(--border);
            display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap;
        }d
        .header h1 { margin: 0 0 6px; }
        .header p { margin: 0; color: var(--muted); }
        .content { padding: 24px 28px 30px; }
        .btn, .btn-secondary {
            border: none; border-radius: 10px; padding: 11px 16px;
            text-decoration: none; font-weight: bold; cursor: pointer;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary {
            background: white; color: var(--text); border: 1px solid var(--border);
        }
        .filter-bar {
            display: flex; gap: 12px; flex-wrap: wrap; margin-bottom: 20px;
        }
        select {
            padding: 11px 12px; border: 1px solid var(--border);
            border-radius: 10px; background: white; min-width: 240px;
        }
        table { width: 100%; border-collapse: collapse; }
        th, td { padding: 14px 16px; border-bottom: 1px solid var(--border); text-align: left; }
        th { background: #f8fafc; color: var(--muted); text-transform: uppercase; font-size: 0.85rem; }
        th a {
            color: var(--muted);
            text-decoration: none;
            font-weight: 600;
        }
        th a:hover {
            color: var(--muted);
            text-decoration: underline;
        }
        .flash {
            padding: 12px 14px; border-radius: 12px; margin-bottom: 16px;
            border: 1px solid;
        }
        .flash-success {
            background: var(--success-bg); border-color: var(--success-border); color: var(--success-text);
        }
        .flash-error {
            background: var(--error-bg); border-color: var(--error-border); color: var(--error-text);
        }
        .empty-state { padding-top: 10px; color: var(--muted); }
    </style>
</head>
<body>
    <div class="container">
        <div class="card">
            <div class="header">
                <div>
                    <h1>Financial Insights</h1>
                    <p>Compare average financial performance by genre, distributor, director, actor, or release year.</p>
                </div>
                <a class="btn-secondary" href="{{ url_for('home') }}">Back</a>
            </div>

            <div class="content">
                """ + BASE_FLASH_BLOCK + """
                <form method="get" class="filter-bar">
                    <select name="group_by">
                        <option value="genre" {% if group_by == 'genre' %}selected{% endif %}>Genre</option>
                        <option value="studio" {% if group_by == 'studio' %}selected{% endif %}>Distributor</option>
                        <option value="director" {% if group_by == 'director' %}selected{% endif %}>Director</option>
                        <option value="actor" {% if group_by == 'actor' %}selected{% endif %}>Actor</option>
                        <option value="release_year" {% if group_by == 'release_year' %}selected{% endif %}>Release Year</option>
                    </select>
                    <button class="btn" type="submit">View</button>
                </form>

                {% if rows %}
                <table>
                    <tr>
                        <th>
                            <a href="{{ url_for('financial_insights', group_by=group_by, sort='group_value', order=get_next_order('group_value')) }}">
                                {{ label_name }}
                                {% if sort == 'group_value' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>

                        <th>
                            <a href="{{ url_for('financial_insights', group_by=group_by, sort='movie_count', order=get_next_order('movie_count')) }}">
                                Movies
                                {% if sort == 'movie_count' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>

                        <th>
                            <a href="{{ url_for('financial_insights', group_by=group_by, sort='avg_roi', order=get_next_order('avg_roi')) }}">
                                Average ROI
                                {% if sort == 'avg_roi' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>

                        <th>
                            <a href="{{ url_for('financial_insights', group_by=group_by, sort='avg_budget', order=get_next_order('avg_budget')) }}">
                                Average Budget
                                {% if sort == 'avg_budget' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>

                        <th>
                            <a href="{{ url_for('financial_insights', group_by=group_by, sort='avg_worldwide_gross', order=get_next_order('avg_worldwide_gross')) }}">
                                Average Worldwide Gross
                                {% if sort == 'avg_worldwide_gross' %}
                                    {{ '▲' if order == 'asc' else '▼' }}
                                {% endif %}
                            </a>
                        </th>
                    </tr>

                    {% for row in rows %}
                    <tr>
                        <td><strong>{{ row.group_value }}</strong></td>
                        <td>{{ row.movie_count }}</td>
                        <td>{{ row.avg_roi|pct }}</td>
                        <td>{{ row.avg_budget|money }}</td>
                        <td>{{ row.avg_worldwide_gross|money }}</td>
                    </tr>
                    {% endfor %}
                </table>
                {% else %}
                <div class="empty-state">No data available yet.</div>
                {% endif %}
            </div>
        </div>
    </div>
</body>
</html>
"""


PREDICT_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>Predict Movie Performance</title>
    <style>
        :root {
            --bg: #f6f8fb;
            --card: #ffffff;
            --text: #1f2937;
            --muted: #6b7280;
            --border: #e5e7eb;
            --accent: #1d4ed8;
            --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff;
            --success-border: #a5f3fc;
            --success-text: #155e75;
            --error-bg: #fef2f2;
            --error-border: #fecaca;
            --error-text: #991b1b;
        }

        * { box-sizing: border-box; }

        body {
            margin: 0;
            font-family: Arial, sans-serif;
            background: var(--bg);
            color: var(--text);
        }

        .container {
            max-width: 1100px;
            margin: 0 auto;
            padding: 32px 20px 48px;
        }

        .card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 20px;
            box-shadow: var(--shadow);
            overflow: hidden;
        }

        .header {
            padding: 24px 28px;
            background: linear-gradient(135deg, #0f172a, #1d4ed8);
            color: white;
        }

        .header h1 { margin: 0 0 6px; }
        .header p { margin: 0; color: rgba(255,255,255,0.88); }

        .content {
            padding: 24px 28px 30px;
        }

        .grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 24px;
        }

        label {
            display: block;
            margin-bottom: 6px;
            font-weight: bold;
        }

        input, select {
            width: 100%;
            padding: 11px 12px;
            border: 1px solid var(--border);
            border-radius: 10px;
            margin-bottom: 16px;
            background: white;
        }

        .section-title {
            margin: 0 0 16px;
            font-size: 1rem;
            color: var(--muted);
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }

        .muted {
            color: var(--muted);
            font-size: 0.9rem;
            margin-top: -8px;
            margin-bottom: 16px;
        }

        .actions {
            display: flex;
            gap: 12px;
            margin-top: 10px;
        }

        .btn, .btn-secondary {
            border: none;
            border-radius: 10px;
            padding: 11px 16px;
            text-decoration: none;
            font-weight: bold;
            cursor: pointer;
        }

        .btn {
            background: var(--accent);
            color: white;
        }

        .btn-secondary {
            background: white;
            color: var(--text);
            border: 1px solid var(--border);
        }

        .flash {
            padding: 12px 14px;
            border-radius: 12px;
            margin-bottom: 16px;
            border: 1px solid;
        }

        .flash-success {
            background: var(--success-bg);
            border-color: var(--success-border);
            color: var(--success-text);
        }

        .flash-error {
            background: var(--error-bg);
            border-color: var(--error-border);
            color: var(--error-text);
        }

        .result-card {
            margin-top: 24px;
        }

        .result-heading {
            margin: 0 0 18px;
        }

        .result-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 18px;
            align-items: stretch;
        }

        .result-box {
            background: #f8fafc;
            border: 1px solid var(--border);
            border-radius: 14px;
            padding: 18px;
            min-height: 170px;
            display: flex;
            flex-direction: column;
            justify-content: flex-start;
        }

        .result-box-title {
            font-weight: bold;
            font-size: 1.05rem;
            margin-bottom: 16px;
        }

        .metric-row,
        .prob-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 16px;
            padding: 10px 0;
            border-top: 1px solid #e5e7eb;
        }

        .result-box-title + .metric-row,
        .result-box-title + .probability-list .prob-row:first-child {
            border-top: none;
            padding-top: 0;
        }

        .metric-label,
        .prob-label {
            color: var(--muted);
            font-weight: 600;
        }

        .metric-value,
        .prob-value {
            font-weight: bold;
            text-align: right;
            white-space: nowrap;
        }

        .metric-value.outlook-value {
            color: var(--accent);
            font-weight: 700;
        }

        .probability-list {
            display: flex;
            flex-direction: column;
            gap: 0;
        }

        @media (max-width: 800px) {
            .result-grid {
                grid-template-columns: 1fr;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="card">
            <div class="header">
                <h1>Predict Movie Performance</h1>
                <p>Estimate box office success before release using historical data.</p>
            </div>

            <div class="content">
                """ + BASE_FLASH_BLOCK + """
                <form method="post">
                    <div class="grid">
                        <div>
                            <h2 class="section-title">Movie Details</h2>

                            <label>Lead Actor</label>
                            <input name="actor_name" required value="{{ form_data.actor_name or '' }}">

                            <label>Director</label>
                            <input name="director_name" required value="{{ form_data.director_name or '' }}">

                            <label>Distributor</label>
                            <input name="studio_name" required value="{{ form_data.studio_name or '' }}">

                            <label>Genres</label>
                            <input name="genres" required value="{{ form_data.genres or '' }}">
                            <div class="muted">Enter one or more genres separated by commas, such as Action, Adventure</div>
                        </div>

                        <div>
                            <h2 class="section-title">Financial Inputs</h2>

                            <label>Production Budget</label>
                            <input name="production_budget" type="number" step="0.01" required value="{{ form_data.production_budget or '' }}">

                            <label>Marketing Budget</label>
                            <input name="marketing_budget" type="number" step="0.01" required value="{{ form_data.marketing_budget or '' }}">

                            <label>Projected Opening Weekend vs Budget</label>
                            <select name="opening_strength" required>
                                <option value="very_weak" {% if form_data.opening_strength == "very_weak" %}selected{% endif %}>Very Weak</option>
                                <option value="weak" {% if form_data.opening_strength == "weak" %}selected{% endif %}>Weak</option>
                                <option value="average" {% if form_data.opening_strength == "average" %}selected{% endif %}>Average</option>
                                <option value="strong" {% if form_data.opening_strength == "strong" %}selected{% endif %}>Strong</option>
                                <option value="breakout" {% if form_data.opening_strength == "breakout" %}selected{% endif %}>Breakout</option>
                            </select>
                            <div class="muted">
                                Represents expected opening weekend strength relative to production budget (higher = stronger).
                            </div>
                        </div>
                    </div>

                    <div class="actions">
                        <button class="btn" type="submit">Predict Performance</button>
                        <a class="btn-secondary" href="{{ url_for('home') }}">Back</a>
                    </div>
                </form>
            </div>
        </div>

        {% if result.override_reason %}
        <div class="flash flash-error" style="margin-bottom: 18px;">
            <strong>Prediction Adjusted:</strong> {{ result.override_reason }}
        </div>
        {% endif %}

        {% if result %}
        <div class="card result-card">
            <div class="content">
                <h2 class="result-heading">Prediction: {{ result.prediction_text }}</h2>
                <p class="muted" style="margin-top: 0; margin-bottom: 18px;">
                    Confidence: {{ result.confidence_pct }}%
                </p>

                <div class="result-grid">
                    <div class="result-box">
                        <div class="result-box-title">ROI Outlook</div>

                        <div class="metric-row">
                            <span class="metric-label">Outlook</span>
                            <span class="metric-value outlook-value">{{ result.roi_outlook }}</span>
                        </div>

                        <div class="metric-row">
                            <span class="metric-label">Weighted ROI Estimate</span>
                            <span class="metric-value">{{ result.expected_roi }}%</span>
                        </div>

                        <div class="metric-row">
                            <span class="metric-label">Likely ROI Band</span>
                            <span class="metric-value">{{ result.roi_range[0] }}% to {{ result.roi_range[1] }}%</span>
                        </div>
                    </div>

                    <div class="result-box">
                        <div class="result-box-title">Class Probabilities</div>

                        <div class="probability-list">
                            {% for cls, p in result.probs.items() %}
                            <div class="prob-row">
                                <span class="prob-label">{{ cls }}</span>
                                <span class="prob-value">{{ (p * 100)|round(1) }}%</span>
                            </div>
                            {% endfor %}
                        </div>
                    </div>
                </div>
            </div>
        </div>
        {% endif %}
    </div>
</body>
</html>
"""


MOVIE_DETAIL_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>{{ movie.title }} - Movie Details</title>
    <style>
        :root {
            --bg: #f6f8fb;
            --card: #ffffff;
            --text: #1f2937;
            --muted: #6b7280;
            --border: #e5e7eb;
            --accent: #1d4ed8;
            --accent-soft: #dbeafe;
            --danger: #991b1b;
            --shadow: 0 10px 30px rgba(15, 23, 42, 0.08);
            --success-bg: #ecfeff;
            --success-border: #a5f3fc;
            --success-text: #155e75;
            --error-bg: #fef2f2;
            --error-border: #fecaca;
            --error-text: #991b1b;
        }
        * { box-sizing: border-box; }
        body { margin: 0; font-family: Arial, sans-serif; background: var(--bg); color: var(--text); }
        .container { max-width: 1100px; margin: 0 auto; padding: 32px 20px 48px; }
        .hero {
            background: linear-gradient(135deg, #0f172a, #1d4ed8);
            color: white;
            border-radius: 20px;
            padding: 28px 32px;
            box-shadow: var(--shadow);
            margin-bottom: 24px;
        }
        .hero h1 { margin: 0 0 8px; font-size: 2rem; }
        .hero p { margin: 0; color: rgba(255,255,255,0.88); }
        .toolbar {
            display: flex;
            gap: 12px;
            margin: 20px 0 24px;
            flex-wrap: wrap;
            align-items: center;
        }
        .btn, .btn-secondary, .btn-danger {
            display: inline-flex;
            align-items: center;
            justify-content: center;
            border: none;
            border-radius: 10px;
            padding: 10px 16px;
            text-decoration: none;
            font-weight: bold;
            cursor: pointer;
            line-height: 1;
        }
        .btn { background: var(--accent); color: white; }
        .btn-secondary { background: white; color: var(--text); border: 1px solid var(--border); }
        .btn-danger { background: #fee2e2; color: var(--danger); }
        .flash {
            padding: 12px 14px;
            border-radius: 12px;
            margin-bottom: 16px;
            border: 1px solid;
        }
        .flash-success {
            background: var(--success-bg);
            border-color: var(--success-border);
            color: var(--success-text);
        }
        .flash-error {
            background: var(--error-bg);
            border-color: var(--error-border);
            color: var(--error-text);
        }
        .grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 24px;
        }
        .card {
            background: var(--card);
            border: 1px solid var(--border);
            border-radius: 18px;
            box-shadow: var(--shadow);
            overflow: hidden;
        }
        .card-header {
            padding: 18px 22px;
            border-bottom: 1px solid var(--border);
            background: #f8fafc;
        }
        .card-header h2 { margin: 0; font-size: 1.1rem; }
        .card-body { padding: 22px; }
        .detail-list { display: grid; gap: 14px; }
        .detail-row {
            display: grid;
            grid-template-columns: 180px 1fr;
            gap: 14px;
            align-items: start;
            padding-bottom: 12px;
            border-bottom: 1px solid #f1f5f9;
        }
        .detail-row:last-child {
            border-bottom: none;
            padding-bottom: 0;
        }
        .label {
            color: var(--muted);
            font-weight: bold;
        }
        .value {
            word-break: break-word;
        }
        .pill {
            display: inline-block;
            padding: 6px 10px;
            border-radius: 999px;
            background: var(--accent-soft);
            color: var(--accent);
            font-size: 0.85rem;
            font-weight: bold;
        }
        form.inline { display: inline; margin: 0; }

        @media (max-width: 800px) {
            .grid { grid-template-columns: 1fr; }
            .detail-row {
                grid-template-columns: 1fr;
                gap: 6px;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="hero">
            <h1>{{ movie.title }}</h1>
            <p>{{ movie.release_year }} • {{ movie.studio_name or 'No distributor listed' }}</p>
        </div>

        """ + BASE_FLASH_BLOCK + """

        <div class="toolbar">
            <a class="btn-secondary" href="{{ url_for('home') }}">Back to Home</a>
            <a class="btn-secondary" href="{{ url_for('search_movies') }}">Search Movies</a>
            <a class="btn" href="{{ url_for('edit_financials', movie_id=movie.movieid) }}">Edit Financials</a>
            <form class="inline" method="post" action="{{ url_for('delete_movie', movie_id=movie.movieid) }}">
                <button class="btn-danger" type="submit" onclick="return confirm('Delete this movie?')">Delete Movie</button>
            </form>
        </div>

        <div class="grid">
            <div class="card">
                <div class="card-header">
                    <h2>Movie Information</h2>
                </div>
                <div class="card-body">
                    <div class="detail-list">
                        <div class="detail-row">
                            <div class="label">Title</div>
                            <div class="value">{{ movie.title }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Release Year</div>
                            <div class="value">{{ movie.release_year }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Lead Actor</div>
                            <div class="value">{{ movie.actor_name or '' }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Director</div>
                            <div class="value">{{ movie.director_name or '' }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Distributor</div>
                            <div class="value">{{ movie.studio_name or '' }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Genres</div>
                            <div class="value">{{ movie.genres or '' }}</div>
                        </div>
                    </div>
                </div>
            </div>

            <div class="card">
                <div class="card-header">
                    <h2>Financial Data</h2>
                </div>
                <div class="card-body">
                    <div class="detail-list">
                        <div class="detail-row">
                            <div class="label">Production Budget</div>
                            <div class="value">{{ movie.production_budget|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Marketing Budget</div>
                            <div class="value">{{ movie.marketing_budget|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Opening Weekend</div>
                            <div class="value">{{ movie.opening_weekend|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Domestic Gross</div>
                            <div class="value">{{ movie.domestic_gross|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">International Gross</div>
                            <div class="value">{{ movie.international_gross|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Worldwide Gross</div>
                            <div class="value">{{ movie.worldwide_gross|money }}</div>
                        </div>
                    </div>
                </div>
            </div>

            <div class="card" style="grid-column: 1 / -1;">
                <div class="card-header">
                    <h2>Analysis</h2>
                </div>
                <div class="card-body">
                    <div class="detail-list">
                        <div class="detail-row">
                            <div class="label">ROI</div>
                            <div class="value">{{ movie.roi|pct }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Estimated Profit</div>
                            <div class="value">{{ movie.estimated_profit|money }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Opening Weekend Ratio</div>
                            <div class="value">{{ movie.opening_ratio|pct }}</div>
                        </div>
                        <div class="detail-row">
                            <div class="label">Classification</div>
                            <div class="value"><span class="pill">{{ movie.classification or '' }}</span></div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>
</body>
</html>
"""


@app.route("/")
def home():
    sort = request.args.get("sort", "release_year")
    order = request.args.get("order", "desc")

    valid_columns = {
        "title": "m.title",
        "release_year": "m.release_year",
        "actor_name": "a.actor_name",
        "director_name": "d.director_name",
        "studio_name": "s.studio_name",
        "production_budget": "f.production_budget",
        "worldwide_gross": "f.worldwide_gross",
        "roi": "an.ROI"
    }

    sort_column = valid_columns.get(sort, "m.release_year")
    order = "asc" if order == "asc" else "desc"

    def get_next_order(col):
        if col == sort:
            return "asc" if order == "desc" else "desc"
        return "asc"

    with get_connection() as conn:
        with conn.cursor() as cur:
            query = f"""
                SELECT
                    m.movieID,
                    m.title,
                    m.release_year,
                    a.actor_name,
                    d.director_name,
                    s.studio_name,
                    COALESCE(string_agg(DISTINCT g.genre_name, ', ' ORDER BY g.genre_name), '') AS genres,
                    f.production_budget,
                    f.worldwide_gross,
                    an.ROI AS roi,
                    an.classification
                FROM Movie m
                LEFT JOIN Actor a ON m.actorID = a.actorID
                LEFT JOIN Director d ON m.directorID = d.directorID
                LEFT JOIN Studio s ON m.studioID = s.studioID
                LEFT JOIN MoviesGenres mg ON m.movieID = mg.movieID
                LEFT JOIN Genres g ON mg.genreID = g.genreID
                LEFT JOIN Financial f ON m.movieID = f.movieID
                LEFT JOIN Analysis an ON m.movieID = an.movieID
                GROUP BY
                    m.movieID, m.title, m.release_year,
                    a.actor_name, d.director_name, s.studio_name,
                    f.production_budget, f.worldwide_gross,
                    an.ROI, an.classification
                ORDER BY {sort_column} {order};
            """
            cur.execute(query)
            movies = cur.fetchall()

    return render_template_string(
        HOME_TEMPLATE,
        movies=movies,
        sort=sort,
        order=order,
        get_next_order=get_next_order
    )


@app.route("/add-movie", methods=["GET", "POST"])
def add_movie():
    form_data = {
        "title": "",
        "release_year": "",
        "actor_name": "",
        "director_name": "",
        "studio_name": "",
        "genres": "",
        "production_budget": "",
        "opening_weekend": "",
        "domestic_gross": "",
        "international_gross": "",
    }

    if request.method == "POST":
        form_data = {key: request.form.get(key, "").strip() for key in form_data}

        try:
            title = form_data["title"]
            release_year = int(form_data["release_year"])
            actor_name = form_data["actor_name"]
            director_name = form_data["director_name"]
            studio_name = form_data["studio_name"]
            genre_names = [g.strip() for g in form_data["genres"].split(",") if g.strip()]

            production_budget = parse_decimal(form_data["production_budget"], "production budget")
            marketing_budget = estimate_marketing_budget(production_budget)
            domestic_gross = parse_decimal(form_data["domestic_gross"], "domestic gross")
            international_gross = parse_decimal(form_data["international_gross"], "international gross")
            opening_weekend = parse_decimal(form_data["opening_weekend"], "opening weekend")

            validate_movie_input(
                title,
                release_year,
                actor_name,
                director_name,
                studio_name,
                genre_names,
                production_budget,
                domestic_gross,
                international_gross,
                opening_weekend,
            )

            analysis = calculate_analysis(
                production_budget,
                marketing_budget,
                domestic_gross,
                international_gross,
                opening_weekend,
            )

            with get_connection() as conn:
                actor_id = get_or_create_id(conn, "Actor", "actorid", "actor_name", actor_name)
                director_id = get_or_create_id(conn, "Director", "directorid", "director_name", director_name)
                studio_id = get_or_create_id(conn, "Studio", "studioid", "studio_name", studio_name)

                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO Movie (title, release_year, studioID, directorID, actorID)
                        VALUES (%s, %s, %s, %s, %s)
                        RETURNING movieID
                        """,
                        (title, release_year, studio_id, director_id, actor_id),
                    )
                    movie_id = cur.fetchone()["movieid"]

                    for genre_name in genre_names:
                        genre_id = get_or_create_id(conn, "Genres", "genreid", "genre_name", genre_name)
                        cur.execute(
                            """
                            INSERT INTO MoviesGenres (movieID, genreID)
                            VALUES (%s, %s)
                            ON CONFLICT DO NOTHING
                            """,
                            (movie_id, genre_id),
                        )

                    cur.execute(
                        """
                        INSERT INTO Financial
                        (movieID, production_budget, marketing_budget, domestic_gross, international_gross, opening_weekend)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (       
                            movie_id,
                            production_budget,
                            marketing_budget,
                            domestic_gross,
                            international_gross,
                            opening_weekend,
                        ),
                    )

                    cur.execute(
                        """
                        INSERT INTO Analysis
                        (movieID, ROI, classification, opening_ratio, estimated_profit)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (
                            movie_id,
                            analysis["roi"],
                            analysis["classification"],
                            analysis["opening_ratio"],
                            analysis["estimated_profit"],
                        ),
                    )

                conn.commit()

            flash("Movie added successfully.", "success")
            return redirect(url_for("home"))

        except ValueError as e:
            flash(str(e), "error")
        except psycopg2.Error as e:
            flash(f"Database error: {e.pgerror or str(e)}", "error")

    return render_template_string(ADD_TEMPLATE, form_data=form_data)


@app.route("/search")
def search_movies():
    q = request.args.get("q", "").strip()
    sort = request.args.get("sort", "title")
    order = request.args.get("order", "asc")

    rows = []

    def get_next_order(column):
        if sort == column:
            return "desc" if order == "asc" else "asc"
        return "asc"
    
    valid_sort_columns = {
        "title": "m.title",
        "release_year": "m.release_year",
        "actor_name": "a.actor_name",
        "director_name": "d.director_name",
        "studio_name": "s.studio_name",
        "roi": "an.ROI",
        "worldwide_gross": "f.worldwide_gross"
    }

    sort_col = valid_sort_columns.get(sort, "m.title")
    order_sql = "ASC" if order == "asc" else "DESC"

    if q:
        with get_connection() as conn:
            with conn.cursor() as cur:
                pattern = f"%{q}%"

                cur.execute(
                    f"""
                    SELECT
                        m.movieID,
                        m.title,
                        m.release_year,
                        a.actor_name,
                        d.director_name,
                        s.studio_name,
                        f.worldwide_gross,
                        an.ROI AS roi,
                        an.classification
                    FROM Movie m
                    LEFT JOIN Actor a ON m.actorID = a.actorID
                    LEFT JOIN Director d ON m.directorID = d.directorID
                    LEFT JOIN Studio s ON m.studioID = s.studioID
                    LEFT JOIN Financial f ON m.movieID = f.movieID
                    LEFT JOIN MoviesGenres mg ON m.movieID = mg.movieID
                    LEFT JOIN Genres g ON mg.genreID = g.genreID
                    LEFT JOIN Analysis an ON m.movieID = an.movieID
                    WHERE m.title ILIKE %s
                       OR a.actor_name ILIKE %s
                       OR d.director_name ILIKE %s
                       OR s.studio_name ILIKE %s
                       OR g.genre_name ILIKE %s
                       OR CAST(m.release_year AS TEXT) ILIKE %s
                    GROUP BY
                        m.movieID, m.title, m.release_year,
                        a.actor_name, d.director_name, s.studio_name,
                        an.ROI, an.classification, f.worldwide_gross
                    ORDER BY {sort_col} {order_sql};
                    """,
                    (pattern, pattern, pattern, pattern, pattern, pattern),
                )

                rows = cur.fetchall()

    return render_template_string(
        SEARCH_TEMPLATE,
        rows=rows,
        q=q,
        sort=sort,
        order=order,
        get_next_order=get_next_order
    )


@app.route("/movie/<int:movie_id>")
def movie_detail(movie_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    m.movieID,
                    m.title,
                    m.release_year,
                    a.actor_name,
                    d.director_name,
                    s.studio_name,
                    COALESCE(string_agg(DISTINCT g.genre_name, ', ' ORDER BY g.genre_name), '') AS genres,
                    f.production_budget,
                    f.marketing_budget,
                    f.domestic_gross,
                    f.international_gross,
                    f.worldwide_gross,
                    f.opening_weekend,
                    an.ROI AS roi,
                    an.classification,
                    an.opening_ratio,
                    an.estimated_profit
                FROM Movie m
                LEFT JOIN Actor a ON m.actorID = a.actorID
                LEFT JOIN Director d ON m.directorID = d.directorID
                LEFT JOIN Studio s ON m.studioID = s.studioID
                LEFT JOIN MoviesGenres mg ON m.movieID = mg.movieID
                LEFT JOIN Genres g ON mg.genreID = g.genreID
                LEFT JOIN Financial f ON m.movieID = f.movieID
                LEFT JOIN Analysis an ON m.movieID = an.movieID
                WHERE m.movieID = %s
                GROUP BY
                    m.movieID, m.title, m.release_year,
                    a.actor_name, d.director_name, s.studio_name,
                    f.production_budget, f.marketing_budget,
                    f.domestic_gross, f.international_gross, f.worldwide_gross, f.opening_weekend,
                    an.ROI, an.classification, an.opening_ratio, an.estimated_profit
                """,
                (movie_id,),
            )
            movie = cur.fetchone()

    if not movie:
        flash("Movie not found.", "error")
        return redirect(url_for("home"))

    return render_template_string(MOVIE_DETAIL_TEMPLATE, movie=movie)


@app.route("/edit-financials/<int:movie_id>", methods=["GET", "POST"])
def edit_financials(movie_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT movieID, title FROM Movie WHERE movieID = %s", (movie_id,))
            movie = cur.fetchone()

            if not movie:
                flash("Movie not found.", "error")
                return redirect(url_for("home"))

            cur.execute("SELECT * FROM Financial WHERE movieID = %s", (movie_id,))
            financials = cur.fetchone()

            if not financials:
                flash("Financial record not found for this movie.", "error")
                return redirect(url_for("home"))

            if request.method == "POST":
                try:
                    production_budget = parse_decimal(request.form["production_budget"], "production budget")
                    marketing_budget = estimate_marketing_budget(production_budget)
                    opening_weekend = parse_decimal(request.form["opening_weekend"], "opening weekend")
                    domestic_gross = parse_decimal(request.form["domestic_gross"], "domestic gross")
                    international_gross = parse_decimal(request.form["international_gross"], "international gross")

                    validate_financial_only(
                        production_budget,
                        domestic_gross,
                        international_gross,
                        opening_weekend,
                    )

                    cur.execute(
                        """
                        UPDATE Financial
                        SET production_budget = %s,
                            marketing_budget = %s,
                            opening_weekend = %s,
                            domestic_gross = %s,
                            international_gross = %s
                        WHERE movieID = %s
                        """,
                        (
                            production_budget,
                            marketing_budget,
                            opening_weekend,
                            domestic_gross,
                            international_gross,
                            movie_id,
                        ),
                    )

                    analysis = calculate_analysis(
                        production_budget,
                        marketing_budget,
                        domestic_gross,
                        international_gross,
                        opening_weekend,
                    )

                    cur.execute(
                        """
                        UPDATE Analysis
                        SET ROI = %s,
                            classification = %s,
                            opening_ratio = %s,
                            estimated_profit = %s
                        WHERE movieID = %s
                        """,
                        (
                            analysis["roi"],
                            analysis["classification"],
                            analysis["opening_ratio"],
                            analysis["estimated_profit"],
                            movie_id,
                        ),
                    )

                    conn.commit()
                    flash("Financials updated and analysis recalculated.", "success")
                    return redirect(url_for("movie_detail", movie_id=movie_id))

                except ValueError as e:
                    flash(str(e), "error")
                    financials = {
                        "production_budget": request.form.get("production_budget", ""),
                        "opening_weekend": request.form.get("opening_weekend", ""),
                        "domestic_gross": request.form.get("domestic_gross", ""),
                        "international_gross": request.form.get("international_gross", ""),
                    }
                except psycopg2.Error as e:
                    flash(f"Database error: {e.pgerror or str(e)}", "error")

    return render_template_string(EDIT_TEMPLATE, movie=movie, financials=financials)


@app.route("/delete-movie/<int:movie_id>", methods=["POST"])
def delete_movie(movie_id):
    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT movieID FROM Movie WHERE movieID = %s", (movie_id,))
            movie = cur.fetchone()

            if not movie:
                flash("Movie not found.", "error")
                return redirect(url_for("home"))

            cur.execute("DELETE FROM Movie WHERE movieID = %s", (movie_id,))
        conn.commit()

    flash("Movie deleted.", "success")
    return redirect(url_for("home"))


@app.route("/financial-insights")
def financial_insights():
    group_by = request.args.get("group_by", "genre")

    sort = request.args.get("sort", "avg_roi")
    order = request.args.get("order", "desc")

    def get_next_order(column):
        if sort == column:
            return "asc" if order == "desc" else "desc"
        return "asc"

    grouping_options = {
        "genre": {
            "label": "Genre",
            "select_expr": "g.genre_name",
            "join_clause": """
                JOIN MoviesGenres mg ON m.movieID = mg.movieID
                JOIN Genres g ON mg.genreID = g.genreID
            """,
        },
        "studio": {
            "label": "Distributor",
            "select_expr": "s.studio_name",
            "join_clause": "JOIN Studio s ON m.studioID = s.studioID",
        },
        "director": {
            "label": "Director",
            "select_expr": "d.director_name",
            "join_clause": "JOIN Director d ON m.directorID = d.directorID",
        },
        "actor": {
            "label": "Actor",
            "select_expr": "a.actor_name",
            "join_clause": "JOIN Actor a ON m.actorID = a.actorID",
        },
        "release_year": {
            "label": "Release Year",
            "select_expr": "m.release_year::text",
            "join_clause": "",
        },
    }

    if group_by not in grouping_options:
        group_by = "genre"

    config = grouping_options[group_by]

    valid_sort_columns = {
        "group_value": "group_value",
        "movie_count": "movie_count",
        "avg_roi": "avg_roi",
        "avg_budget": "avg_budget",
        "avg_worldwide_gross": "avg_worldwide_gross"
    }

    sort_col = valid_sort_columns.get(sort, "avg_roi")
    order_sql = "ASC" if order == "asc" else "DESC"

    query = f"""
        SELECT
            {config['select_expr']} AS group_value,
            COUNT(DISTINCT m.movieID) AS movie_count,
            ROUND(AVG(an.ROI)::numeric, 4) AS avg_roi,
            ROUND(AVG(f.production_budget)::numeric, 2) AS avg_budget,
            ROUND(AVG(f.worldwide_gross)::numeric, 2) AS avg_worldwide_gross
        FROM Movie m
        JOIN Financial f ON m.movieID = f.movieID
        JOIN Analysis an ON m.movieID = an.movieID
        {config['join_clause']}
        GROUP BY group_value
        ORDER BY {sort_col} {order_sql};
    """

    with get_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(query)
            rows = cur.fetchall()

    return render_template_string(
        FINANCIAL_INSIGHTS_TEMPLATE,
        rows=rows,
        group_by=group_by,
        label_name=config["label"],
        sort=sort,
        order=order,
        get_next_order=get_next_order   
    )


FEATURE_COLUMNS = joblib.load("feature_columns.joblib")

@app.route("/predict", methods=["GET", "POST"])
def predict():
    result = None
    experience_lookup = load_experience_lookup()

    form_data = {
        "production_budget": "",
        "marketing_budget": "",
        "actor_name": "",
        "director_name": "",
        "studio_name": "",
        "genres": "",
        "opening_strength": "average",
    }

    if request.method == "POST":
        form_data = {
            "production_budget": request.form.get("production_budget", "").strip(),
            "marketing_budget": request.form.get("marketing_budget", "").strip(),
            "actor_name": request.form.get("actor_name", "").strip(),
            "director_name": request.form.get("director_name", "").strip(),
            "studio_name": request.form.get("studio_name", "").strip(),
            "genres": request.form.get("genres", "").strip(),
            "opening_strength": request.form.get("opening_strength", "average").strip(),
        }

        try:
            production_budget = parse_decimal(form_data["production_budget"], "production budget")
            marketing_budget = parse_decimal(form_data["marketing_budget"], "marketing budget")
            actor_name = form_data["actor_name"]
            director_name = form_data["director_name"]
            studio_name = form_data["studio_name"]
            genres = [g.strip() for g in form_data["genres"].split(",") if g.strip()]
            genres_normalized = {g.lower() for g in genres}
            opening_strength = form_data["opening_strength"]

            if not actor_name:
                raise ValueError("Lead actor is required.")
            if not director_name:
                raise ValueError("Director is required.")
            if not studio_name:
                raise ValueError("Distributor is required.")
            if not genres:
                raise ValueError("At least one genre is required.")
            if production_budget < 0:
                raise ValueError("Production budget cannot be negative.")
            if marketing_budget < 0:
                raise ValueError("Marketing budget cannot be negative.")
            if opening_strength not in OPENING_STRENGTH_MAP:
                raise ValueError("Invalid opening strength.")

            opening_ratio = float(OPENING_STRENGTH_MAP[opening_strength])

            features = build_features(
                production_budget=production_budget,
                marketing_budget=marketing_budget,
                opening_ratio=opening_ratio,
                genres=genres,
                studio_name=studio_name,
                actor_name=actor_name,
                director_name=director_name,
                experience_lookup=experience_lookup,
            )

            X = pd.DataFrame([features])

            for col in FEATURE_COLUMNS:
                if col not in X.columns:
                    X[col] = 0

            X = X[FEATURE_COLUMNS]

            pred = MODEL.predict(X)[0]
            probs = MODEL.predict_proba(X)[0]

            class_probs = {
                cls: float(p)
                for cls, p in zip(MODEL.classes_, probs)
            }

            adjusted_probs, override_reason = apply_budget_guardrails(
                class_probs,
                production_budget,
                marketing_budget,
            )

            class_probs = dict(
                sorted(adjusted_probs.items(), key=lambda item: item[1], reverse=True)
            )

            pred = next(iter(class_probs))

            top_prob = class_probs[pred]
            prediction_text = get_prediction_text(pred, top_prob)
            confidence_pct = round(top_prob * 100, 1)

            class_probs = {
                cls: round(prob, 4)
                for cls, prob in class_probs.items()
            }

            expected_roi = expected_roi_value(class_probs)
            roi_lo, roi_hi = likely_roi_band(class_probs)
            roi_outlook = get_roi_outlook_label(expected_roi)

            result = {
                "prediction": pred,
                "prediction_text": prediction_text,
                "confidence_pct": confidence_pct,
                "probs": class_probs,
                "expected_roi": expected_roi,
                "roi_range": (roi_lo, roi_hi),
                "roi_outlook": roi_outlook,
                "override_reason": override_reason,
            }

        except Exception as e:
            flash(str(e), "error")

    return render_template_string(
        PREDICT_TEMPLATE,
        result=result,
        form_data=form_data,
    )

@app.errorhandler(404)
def not_found(_error):
    return "<h1>404</h1><p>Page not found.</p>", 404


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")