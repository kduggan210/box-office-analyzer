# Movie Box Office Analyzer

A Flask and PostgreSQL web app for browsing the box office performance of about 1,000 films (2000–2025), comparing averages by genre, distributor, director, actor or year, and estimating whether a proposed movie is likely to be a hit, a neutral performer or a flop.

I built this as the semester project for CSC 4710 (Database Systems) at Georgia State University, before I had taken a machine learning course. I've kept it as it was, with a few security fixes, because the [section on what I'd do differently](#what-id-do-differently) is as much a part of the project as the code. A slightly different, improved version is [box-office-prediction](https://github.com/kduggan210/box-office-prediction).

![Home page](docs/home.png)

## What it does

- **Browse and sort** every film with its budget, worldwide gross, ROI and a classification (Hit, Moderate Success, Break-Even, Flop, Bomb).
- **Movie detail pages** with metadata, financials, estimated profit and opening-weekend ratio.
- **Add, edit and delete** movies. ROI and classification are recalculated on every save.
- **Search** by title, actor, director, distributor, genre or year, with partial matches.
- **Financial Insights:** average ROI, budget and gross grouped by genre, distributor, director, actor or release year.
- **Predict:** enter a lead actor, director, distributor, genres, budgets and expected opening strength, and get Hit/Neutral/Flop probabilities with a weighted ROI estimate and range.

## How it works

| File | Purpose |
| --- | --- |
| `app.py` | Flask app: routes, SQL queries, ROI calculations, and the prediction page |
| `importer.py` | Pulls metadata from the TMDB API and grosses from Box Office Mojo, cleans them, and loads them into PostgreSQL |
| `train.py` | Builds features from the database and trains a calibrated random forest classifier |
| `schema.sql` | Database schema (9 tables, normalized to BCNF) |
| `seed.sql` | Data for 1,039 films |
| `model.joblib`, `feature_columns.joblib` | The trained model the app loads |

The included model was retrained with scikit-learn 1.9.1 for this release, so predictions may differ slightly from those in the original course report.

**Profitability model.** Box Office Mojo reports gross, not what the studio keeps, and marketing budgets are rarely published. The app estimates both:

- Marketing budget = 40% of production budget under $20M, 55% under $80M, 60% above
- Studio revenue = 60% of opening weekend + 50% of the rest of domestic gross + 40% of international gross
- ROI = (studio revenue − production − marketing) ÷ (production + marketing)

![Database schema](docs/erd.png)

## Setup

**Requirements:** Python 3.10+ and PostgreSQL 18 (the SQL dumps were made with `pg_dump` 18).

1. **Install dependencies**
   ```
   python -m venv .venv
   .venv\Scripts\Activate.ps1        # Windows PowerShell
   pip install -r requirements.txt
   ```
2. **Create the database and load the data**
   ```
   createdb -U postgres boxoffice_db
   psql -U postgres -d boxoffice_db -f schema.sql
   psql -U postgres -d boxoffice_db -f seed.sql
   ```
3. **Configure.** Copy `.env.example` to `.env` and fill in your PostgreSQL password and a random `FLASK_SECRET_KEY`. `TMDB_API_KEY` is only needed to run `importer.py`.
4. **Run**
   ```
   python app.py
   ```
   Then open http://127.0.0.1:5000.

To rebuild the model after changing the data, run `python train.py`.

## What I'd do differently

I took a machine learning course after finishing this project. Looking back with that knowledge, the prediction feature has real flaws. I'm listing them because finding them taught me more than building it did.

**1. The model sees part of the answer.** One of its strongest features is opening weekend ÷ production budget. But a movie's opening weekend isn't known until after release, so a pre-release prediction can't actually use it. The Predict page works around this by asking the user to guess "opening strength," which mostly asks them to guess the outcome.

**2. The labels come from my own formulas.** Hit/Flop labels come from ROI, and ROI depends on an estimated marketing budget and assumed revenue shares. So the model partly learns my assumptions instead of how films really perform. Marketing budget is also a feature, but in the training data it's always exactly 40%, 55% or 60% of the production budget. When a user types any other value, the model is outside anything it has seen. The hand-tuned "guardrails" that adjust the probabilities for extreme budgets were patching this symptom instead of fixing the cause.

**3. Some data is made up.** When Box Office Mojo didn't list an opening weekend, the importer filled in 25% of domestic gross. That happened for 17 of the 1,039 films. *Get Out*, for example, is stored with an opening of about $44M, but its real opening was about $33M. The data also includes a 2011 re-release (*Kill Bill: The Whole Bloody Affair*) that counts as a $55M-budget bomb. Imputed values should have been flagged, or the rows dropped.

**4. The test split was too optimistic.** The model was evaluated on a random 20% of films, so it was tested on the same years it learned from. For forecasting new releases, it should be trained on older films and tested on newer ones.

**What I did about it.** In [box-office-prediction](https://github.com/kduggan210/box-office-prediction) I rebuilt the dataset (about 3,000 wide releases) and used only information available before release. It predicts domestic gross directly instead of a label built from my own formulas, tests on 2022–2025 films after training on 2000–2019, and includes an error analysis and a list of known limitations.

**What still holds up.** The normalized schema, the search and insights pages, and two things testing taught me. First, opening ÷ *domestic* gross measures how front-loaded a film is, so a high value predicted worse results, not better. Second, raw actor and director film counts made the model call almost any familiar name a hit until I simplified them to "established / not established" flags.

## Data sources

- [TMDB](https://www.themoviedb.org/) for titles, cast, crew and genres. This product uses the TMDB API but is not endorsed or certified by TMDB.
- [Box Office Mojo](https://www.boxofficemojo.com/) for grosses, opening weekends and distributors.

The code is MIT licensed. Film data comes from Box Office Mojo and TMDB and remains subject to their terms.
