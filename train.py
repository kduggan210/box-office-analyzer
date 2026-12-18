import re
import psycopg2
import pandas as pd
import numpy as np
import joblib
import os

from sklearn.model_selection import train_test_split
from sklearn.compose import ColumnTransformer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from sklearn.metrics import classification_report
from sklearn.ensemble import RandomForestClassifier
from sklearn.calibration import CalibratedClassifierCV
from dotenv import load_dotenv

load_dotenv()

DB_CONFIG = {
    "host": os.getenv("DB_HOST", "localhost"),
    "port": int(os.getenv("DB_PORT", 5432)),
    "dbname": os.getenv("DB_NAME", "boxoffice_db"),
    "user": os.getenv("DB_USER", "postgres"),
    "password": os.environ["DB_PASSWORD"],
}

QUERY = """
SELECT
    m.movieid,
    m.release_year,
    f.production_budget,
    f.marketing_budget,
    f.opening_weekend,
    f.domestic_gross,
    f.worldwide_gross,
    s.studio_name,
    a.actor_name,
    d.director_name,
    an.classification,
    an.roi,
    string_agg(DISTINCT g.genre_name, ',') AS genres
FROM movie m
JOIN financial f ON m.movieid = f.movieid
JOIN analysis an ON m.movieid = an.movieid
LEFT JOIN studio s ON m.studioid = s.studioid
LEFT JOIN actor a ON m.actorid = a.actorid
LEFT JOIN director d ON m.directorid = d.directorid
LEFT JOIN moviesgenres mg ON m.movieid = mg.movieid
LEFT JOIN genres g ON mg.genreid = g.genreid
GROUP BY
    m.movieid,
    m.release_year,
    f.production_budget,
    f.marketing_budget,
    f.opening_weekend,
    f.domestic_gross,
    f.worldwide_gross,
    s.studio_name,
    a.actor_name,
    d.director_name,
    an.classification,
    an.roi;
"""


GENRES = [
    "Action",
    "Fantasy",
    "Adventure",
    "Drama",
    "War",
    "Science Fiction",
    "Crime",
    "Thriller",
    "Comedy",
    "Romance",
    "Family",
    "Animation",
    "Horror",
    "Mystery",
    "Music",
    "History",
    "Western",
]


LABEL_MAP = {
    "Bomb": "Flop",
    "Flop": "Flop",
    "Break-Even": "Neutral",
    "Moderate Success": "Neutral",
    "Hit": "Hit",
}


def normalize_name(name):
    if pd.isna(name) or name is None:
        return ""
    name = str(name).strip().lower()
    name = re.sub(r"[^a-z0-9\s]", "", name)
    name = re.sub(r"\s+", " ", name)
    return name


def load_data():
    print("Loading data...")
    conn = psycopg2.connect(**DB_CONFIG)
    try:
        df = pd.read_sql(QUERY, conn)
    finally:
        conn.close()

    print(f"Loaded {len(df)} rows")
    return df


def map_labels(df):
    df = df.copy()
    df["model_label"] = df["classification"].map(LABEL_MAP)
    return df.dropna(subset=["model_label"])


def clean_base_columns(df):
    df = df.copy()

    numeric_cols = [
        "production_budget",
        "marketing_budget",
        "opening_weekend",
        "worldwide_gross",
        "release_year",
        "roi",
    ]
    for col in numeric_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    text_cols = ["studio_name", "actor_name", "director_name", "genres"]
    for col in text_cols:
        df[col] = df[col].fillna("").astype(str).str.strip()

    df["studio_name"] = df["studio_name"].replace("", "Unknown")
    df["actor_name"] = df["actor_name"].apply(normalize_name)
    df["director_name"] = df["director_name"].apply(normalize_name)

    return df


def add_early_release_features(df):
    df = df.copy()

    df["opening_weekend"] = df["opening_weekend"].fillna(0)
    df["production_budget"] = pd.to_numeric(df["production_budget"], errors="coerce").fillna(0)

    df["has_opening_signal"] = (df["opening_weekend"] > 0).astype(int)

    df["opening_to_budget_ratio"] = np.where(
        df["production_budget"] > 0,
        df["opening_weekend"] / df["production_budget"],
        0.0,
    )

    df["opening_to_budget_ratio"] = (
        pd.to_numeric(df["opening_to_budget_ratio"], errors="coerce")
        .replace([np.inf, -np.inf], 0)
        .fillna(0)
        .clip(lower=0, upper=3)
    )

    return df


def add_log_budget_features(df):
    df = df.copy()

    df["production_budget"] = df["production_budget"].fillna(0).clip(lower=0)
    df["marketing_budget"] = df["marketing_budget"].fillna(0).clip(lower=0)

    df["log_production_budget"] = np.log1p(df["production_budget"])
    df["log_marketing_budget"] = np.log1p(df["marketing_budget"])

    return df


def add_budget_features(df):
    df = df.copy()

    df["marketing_to_production_ratio"] = np.where(
        df["production_budget"] > 0,
        df["marketing_budget"] / df["production_budget"],
        0.0,
    )

    df["marketing_to_production_ratio"] = (
        pd.to_numeric(df["marketing_to_production_ratio"], errors="coerce")
        .replace([np.inf, -np.inf], 0)
        .fillna(0)
        .clip(lower=0, upper=5)
    )

    budget = df["production_budget"].fillna(0)

    df["is_micro_budget"] = (budget < 10_000_000).astype(int)
    df["is_low_budget"] = ((budget >= 10_000_000) & (budget < 40_000_000)).astype(int)
    df["is_mid_budget"] = ((budget >= 40_000_000) & (budget < 100_000_000)).astype(int)
    df["is_major_budget"] = ((budget >= 100_000_000) & (budget < 200_000_000)).astype(int)
    df["is_blockbuster_budget"] = ((budget >= 200_000_000) & (budget < 300_000_000)).astype(int)
    df["is_extreme_budget"] = (budget >= 300_000_000).astype(int)

    return df


def add_experience_features(train_df, full_df):
    train_df = train_df.copy()
    full_df = full_df.copy()

    actor_stats = (
        train_df.groupby("actor_name", dropna=False)
        .agg(actor_films=("movieid", "count"))
        .reset_index()
    )
    actor_stats["actor_log_films"] = np.log1p(actor_stats["actor_films"])
    actor_stats["is_established_actor"] = (actor_stats["actor_films"] >= 5).astype(int)

    director_stats = (
        train_df.groupby("director_name", dropna=False)
        .agg(director_films=("movieid", "count"))
        .reset_index()
    )
    director_stats["director_log_films"] = np.log1p(director_stats["director_films"])
    director_stats["is_established_director"] = (director_stats["director_films"] >= 4).astype(int)

    full_df = full_df.merge(
        actor_stats[
            ["actor_name", "actor_films", "actor_log_films", "is_established_actor"]
        ],
        on="actor_name",
        how="left",
    )

    full_df = full_df.merge(
        director_stats[
            ["director_name", "director_films", "director_log_films", "is_established_director"]
        ],
        on="director_name",
        how="left",
    )

    full_df["actor_films"] = full_df["actor_films"].fillna(0)
    full_df["director_films"] = full_df["director_films"].fillna(0)
    full_df["actor_log_films"] = full_df["actor_log_films"].fillna(0)
    full_df["director_log_films"] = full_df["director_log_films"].fillna(0)
    full_df["is_established_actor"] = full_df["is_established_actor"].fillna(0).astype(int)
    full_df["is_established_director"] = full_df["is_established_director"].fillna(0).astype(int)

    return full_df


def add_genre_features(df):
    df = df.copy()
    df["genres"] = df["genres"].fillna("").astype(str)

    genres_normalized = df["genres"].str.lower()

    for g in GENRES:
        df[f"genre_{g}"] = genres_normalized.str.contains(
            g.lower(),
            case=False,
            regex=False,
        ).astype(int)

    return df


def build_feature_lists():
    genre_cols = [f"genre_{g}" for g in GENRES]

    num_features = [
        "log_production_budget",
        "log_marketing_budget",
        "marketing_to_production_ratio",
        "is_micro_budget",
        "is_low_budget",
        "is_mid_budget",
        "is_major_budget",
        "is_blockbuster_budget",
        "is_extreme_budget",
        "opening_to_budget_ratio",
        "has_opening_signal",
        "actor_log_films",
        "director_log_films",
        "is_established_actor",
        "is_established_director",
    ] + genre_cols

    cat_features = ["studio_name"]

    return num_features, cat_features


def train_and_calibrate(df):
    num_features, cat_features = build_feature_lists()

    X = df[num_features + cat_features].copy()
    y = df["model_label"].copy()

    X["studio_name"] = X["studio_name"].fillna("Unknown").replace("", "Unknown")

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.2,
        stratify=y,
        random_state=42,
    )

    preprocessor = ColumnTransformer(
        transformers=[
            ("cat", OneHotEncoder(handle_unknown="ignore"), cat_features),
            ("num", "passthrough", num_features),
        ]
    )

    base_model = RandomForestClassifier(
        n_estimators=500,
        max_depth=16,
        min_samples_leaf=8,
        class_weight="balanced_subsample",
        random_state=42,
        n_jobs=-1,
    )

    pipeline = Pipeline([
        ("preprocessor", preprocessor),
        ("model", base_model),
    ])

    print("\nTraining base model...")
    pipeline.fit(X_train, y_train)

    print("\nBase model evaluation:")
    print(classification_report(y_test, pipeline.predict(X_test)))

    print("\nCalibrating probabilities...")
    calibrated = CalibratedClassifierCV(
        estimator=pipeline,
        method="isotonic",
        cv=5,
    )
    calibrated.fit(X_train, y_train)

    return calibrated, X.columns.tolist(), pipeline


def print_feature_importance(pipeline):
    model = pipeline.named_steps["model"]
    pre = pipeline.named_steps["preprocessor"]

    cat_names = list(
        pre.named_transformers_["cat"].get_feature_names_out(["studio_name"])
    )
    num_names = pre.transformers_[1][2]
    feature_names = cat_names + list(num_names)

    importances = model.feature_importances_

    print("\nTop feature importances:")
    ranked = sorted(zip(feature_names, importances), key=lambda x: x[1], reverse=True)
    for name, value in ranked[:25]:
        print(f"{name:<30} {value:.4f}")


if __name__ == "__main__":
    df = load_data()
    df = map_labels(df)
    df = clean_base_columns(df)
    df = add_early_release_features(df)
    df = add_log_budget_features(df)
    df = add_budget_features(df)

    train_df, _ = train_test_split(
        df,
        stratify=df["model_label"],
        test_size=0.2,
        random_state=42,
    )

    df = add_experience_features(train_df, df)
    df = add_genre_features(df)

    model, feature_columns, base_pipeline = train_and_calibrate(df)
    print_feature_importance(base_pipeline)

    joblib.dump(model, "model.joblib")
    joblib.dump(feature_columns, "feature_columns.joblib")

    print("\nModel saved to model.joblib")
    print("Feature columns saved to feature_columns.joblib")