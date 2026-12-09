## LeadAI for ERPNext

Find businesses in any Indian city by industry, check their websites for emails, phones and a
contact person, and turn the ones you tick into ERPNext Leads, without duplicates.

Free to run: company data comes from Overture Maps and OpenStreetMap, contact details from each
company's own website. No API keys.

### Install

```bash
cd /home/frappe/frappe-bench
bench get-app https://github.com/Anshum25/leadai_erp     # or: bench get-app /path/to/leadai_erp
bench --site <your-site> install-app leadai_erp
bench --site <your-site> migrate                          # not always needed, safe to run
bench build --app leadai_erp
sudo supervisorctl restart all                            # or: bench restart
```

Searches run in a background worker on the **long** queue, so the bench workers must be running
(they are in a normal supervisor setup).

Optional, for websites that only work with JavaScript (needs about 1.5 GB extra RAM):

```bash
./env/bin/pip install "crawl4ai>=0.7"
./env/bin/python -m playwright install --with-deps chromium
```

then tick **Open JavaScript websites in a browser** in **LeadAI Settings**.

### Use

1. Open **LeadAI Search** (`/app/leadai-search`, or **Find with LeadAI** on the Lead list).
2. Choose state, city, area (optional) and industry, or type your own words. Press **Find**.
3. Companies appear in about 30 seconds the first time a city is searched (a few seconds after
   that). Emails and contact names fill in while websites are checked.
4. Tick companies and press **Create Leads**.

Existing Leads are matched by LeadAI company ID, website, phone (last 10 digits) and email.
A match only gets its empty fields filled; nothing a salesperson typed is overwritten.

On a Lead, **LeadAI → Log call result** records whether the number worked.

### What it adds

| Item | Purpose |
|---|---|
| Page **LeadAI Search** | Search, map, filters, tick and create Leads |
| DocType **LeadAI Company** | Every company found, merged across searches (one row per company) |
| DocType **LeadAI Search** | Each search and its progress |
| DocType **LeadAI Search Result** | Which companies a search found |
| Single **LeadAI Settings** | Websites checked at once, browser on/off, Lead Source, country |
| Custom fields on **Lead** | Section "LeadAI": company ID, products, phone type, map, call result and more |
| Lead Source **LeadAI** | Set on every Lead it creates |

Data files (city downloads, website cache) are kept in `sites/<site>/private/leadai`. They are
not part of backups and can be deleted at any time; they are rebuilt when needed.

Roles: Sales User and Sales Manager can search and create Leads. System Manager can change
settings.

### Uninstall

```bash
bench --site <your-site> uninstall-app leadai_erp
```

The LeadAI custom fields on Lead are removed. Leads that were created stay.

### How searching works

1. Find the city with OpenStreetMap (Nominatim); area list from Overpass.
2. Download every place in the city from Overture Maps once (kept 45 days).
3. Keep companies of the chosen industry (category or words in the name), drop wrong ones
   (clinics, tyre shops, travel agents for business industries).
4. Merge duplicate listings, pull product lists out of names, link sister firms.
5. Visit each company website (home plus up to 4 contact/about pages, respecting robots.txt)
   for emails, phones and a contact person. Nothing is guessed.
6. Check the site belongs to the company, the email domain receives mail, and which phone
   numbers are published on the site.

### Data sources and licences

- Places: Overture Maps Foundation (CDLA Permissive 2.0, some sources Apache 2.0 or CC0)
- Areas, geocoding and map tiles: © OpenStreetMap contributors (ODbL)
- State and city list: [countries-states-cities-database](https://github.com/dr5hn/countries-states-cities-database) (ODbL)

OpenStreetMap's free servers ask for light use: LeadAI looks each city up once and keeps the result.

Before using contact data for marketing in India, check the DPDP Act and TRAI's NCPR (DND) rules.

### License

MIT
