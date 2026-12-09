# LeadAI

Find businesses in any Indian city by industry, with phone, email, website, contact person
and map location. Free to run: no paid APIs and no API keys.

## How it works

1. **Find the city** with OpenStreetMap (Nominatim). Area lists come from Overpass.
2. **Download every place in the city** from [Overture Maps](https://overturemaps.org) once
   (about 25 seconds), saved in `data/cities/` for 45 days.
3. **Filter** by industry (category or words in the name, see `app/industries.py`), area,
   and block words (clinics, tyre shops, travel agents for business industries).
4. **Merge duplicates** (`app/dedupe.py`): same business listed twice, products stuffed into
   names, branches. Sister firms are linked, not merged. Each company gets a fixed ID (`key`).
5. **Visit each company website** (`app/enrich.py`): home page plus up to 4 contact/about pages,
   using plain HTTP first and Crawl4AI's browser for JavaScript sites. Respects `robots.txt`.
   Collects emails, phones and a contact person. Nothing is guessed.
6. **Check**: does the site really belong to this company, does the email domain receive mail,
   which phone numbers are published on the site, mobile or landline.

## Run it

Windows: double-click `start.bat` (this PC only) or `start-network.bat` (other devices on the
same network, no password).

Linux or any server:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m playwright install --with-deps chromium
.venv/bin/python run.py            # http://127.0.0.1:8765, this machine only
.venv/bin/python run.py --lan      # all network interfaces, no password
```

Settings (environment variables):

| Variable | Meaning | Default |
|---|---|---|
| `PORT` | Port. Setting it turns on hosted mode (all interfaces, password required) | 8765 |
| `LEADAI_PASSWORD` | Login password, 12+ characters. Required in hosted mode | none |
| `LEADAI_DATA` | Folder for the city and website cache | `./data` |
| `LEADAI_SITES` | Websites checked at the same time | 20 |
| `LEADAI_BROWSERS` | Browser pages open at the same time | 3 |

`Dockerfile` builds the hosted version (set `PORT` and `LEADAI_PASSWORD`, mount `/data`).

## API

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | States with cities, and the industry list |
| GET | `/api/areas?state=&city=` | Areas in a city |
| POST | `/api/search` | Start a search. Body: `state`, `city`, `area`, `industry` or `custom`, `radius`, `replaces`. Returns `{id}` |
| GET | `/api/search/{id}?since=-1` | Progress and rows. `since` = value of `done` from the last call, to get only changed rows |
| GET | `/api/search/{id}/export` | Excel file |
| GET | `/healthz` | Health check, never needs a password |

Each row includes `key` (stable company ID), `name`, `also_known_as`, `products`, `locations`,
`related`, `phones`, `phone_info` (type, on_site, listings, shared), `emails`, `email_ok`,
`website`, `site_status`, `contact`, `contact_role`, `contact_source`, `address`, `lat`, `lon`,
`map`, `category`, `confidence`.

Two searches run at once, five more wait, more get HTTP 429.

## Data sources and licences

- Places: Overture Maps Foundation (CDLA Permissive 2.0, with some sources under Apache 2.0 or CC0)
- Areas, geocoding and map tiles: © OpenStreetMap contributors (ODbL)
- State and city list (`app/india.json`): [countries-states-cities-database](https://github.com/dr5hn/countries-states-cities-database) (ODbL)

Before using contact data for marketing in India, check the DPDP Act and TRAI's NCPR (DND) rules.
