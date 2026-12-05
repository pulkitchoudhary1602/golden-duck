# Golden Duck 🦆

A daily cricket trivia game where rare answers score more.

Inspired by the daily rarity-trivia format of Krillion.io. All questions, branding and code are original.
Data: ball-by-ball IPL data from [Cricsheet](https://cricsheet.org) (open data).

## Quick start

    docker compose up -d
    cd backend && python -m venv .venv && .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    uvicorn app.main:app --reload

## Loading data

Download `ipl_json.zip` from cricsheet.org/downloads, unzip into `data/ipl/`, then:

    python scripts\load_matches.py
    python scripts\load_deliveries.py