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

**Optional but recommended: the government company register (MCA).** It adds official status
(Active / Strike Off), registration date and paid-up capital, hides closed companies and finds
registered companies that no map lists. It needs a free data.gov.in API key:

1. Sign up at https://data.gov.in (free) and copy your API key from **My Account**.
2. Paste it in **LeadAI Settings → data.gov.in API key**, save, then press
   **Download company register** and pick your state (a few minutes; refreshed monthly).

Searches run in a background worker on the **long** queue, so the bench workers must be running
(they are in a normal supervisor setup).

Optional, for websites that only work with JavaScript (needs about 1.5 GB extra RAM):

```bash
./env/bin/pip install "crawl4ai>=0.7"
./env/bin/python -m playwright install --with-deps chromium
```

then tick **Open JavaScript websites in a browser** in **LeadAI Settings**.

### Use

1. Open **LeadAI Finder** (or **Find with LeadAI** on the Lead list). It opens empty.
2. Choose state, city, area (optional) and one or more industries, or type a business keyword.
   Results load by themselves; the first search in a city takes about a minute.
3. Tick companies and press **Add to Leads**.

Every filter searched is kept under **LeadAI Search Result**; **Show companies** opens it again.

Existing Leads are matched by LeadAI company ID, website, phone (last 10 digits) and email.
A match only gets its empty fields filled; nothing a salesperson typed is overwritten.

On a Lead, **LeadAI → Log call result** records whether the number worked. Every later search
uses it: a number that reached the right company makes it **Confirmed**; failed numbers are flagged.

### Trust levels

| Level | Meaning |
|---|---|
| Found | One map listing; nothing else confirms it yet |
| Likely | Two or more checks agree: website matches, listed by several sources, email domain works |
| Verified | Registered and Active with the government (MCA), or its phone is published on its own website |
| Confirmed | A salesperson's call reached the right company |
| Closed | The government register says struck off, dissolved, in liquidation or merged (hidden by default) |

Hover the label to see why. Warnings: old listing (not updated for 3+ years), website not
opening, every number failed when called.

### Company size

| Field | Where it comes from, best first |
|---|---|
| Established | Government registration date; the company website ("since 1998", "25 years of experience"); domain age (rough) |
| Employees | The company website ("team of 150+") |
| Turnover | The company website ("turnover ₹45 crore") |
| Paid-up capital | Government register |
| Size estimate | Roof area of the building the company is in (free building outlines). Skipped for shared buildings |

Every value shows its source. Exact revenue and employee counts are not public for free: for
important Leads, **LeadAI → Check size on GST / EPFO** opens the official searches, and the Lead has
fields for the GST turnover slab and employees with PF.

### Fresh data

- Map data: re-downloaded as soon as Overture publishes its monthly release.
- Websites: a saved copy up to 7 days old is used.
- Each listing shows who lists it (Facebook, Bing Maps…) and when that listing last changed.
- Register: refreshed monthly from data.gov.in.

### Industrial estates

The **Area** list shows industrial estates (GIDC, MIDC, industrial parks) first. Estates mapped in
OpenStreetMap with a boundary are searched by that boundary, so only companies inside the estate
are listed; with the register, registered companies whose address names the estate are added.

### LeadAI Finder: saved results

Every Finder result is saved in the site database, one per filter. When
anybody searches the same filter again, the saved result is shown with its date. **Load more**
searches the whole filter again in the background: a newer monthly map release is downloaded first
if there is one, new companies are marked **New** and shown first, and the saved result is replaced.
If it fails, the saved result stays.

### Mail Leads

**Mail Settings** connects a mailbox (IMAP, port 993). Saving tests the login. Every 15 minutes new
mail is read and enquiries appear on **Mail Leads** with the person, phone, email and what they
asked. Tick them and press **Add to Leads**; the mail text is added to the Lead as a comment.

- Read-only: nothing is sent, deleted or marked as read. Attachments are not downloaded.
- Private: each user sees only what was found in the mailboxes they connected.
- Rules on this server decide what is an enquiry (no AI service). Other mail is not saved.
- Gmail and Yahoo need an app password. Outlook, Hotmail and Microsoft 365 do not accept
  passwords for IMAP any more, so they cannot be connected.

The bench scheduler and the **long** queue worker must be running.

### What it adds

| Item | Purpose |
|---|---|
| Page **LeadAI Finder** | Search, filters, tick and create Leads |
| DocType **LeadAI Company** | Every company found, merged across searches (one row per company) |
| DocTypes **LeadAI Search**, **LeadAI Search Result** | Old searches from the removed LeadAI Search page |
| DocType **LeadAI Saved Search** | Every filter searched on the Finder and its companies (**LeadAI Search Result** in the sidebar) |
| Page **Mail Leads** | Enquiries found in the user's own mail |
| DocType **LeadAI Mail Account** | Connected mailboxes, password encrypted |
| DocType **LeadAI Mail Lead** | Enquiries found, one row per sender |
| DocType **LeadAI Phone Check** | Call results from salespeople, reused by every search |
| Single **LeadAI Settings** | Websites checked at once, browser on/off, building sizes, data.gov.in key, Lead Source |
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
- Company register: Ministry of Corporate Affairs via [data.gov.in](https://www.data.gov.in/catalog/company-master-data) (Government Open Data License - India)
- Building outlines: Overture Maps Foundation (ODbL / CDLA)
- Domain registration dates: public RDAP records

OpenStreetMap's free servers ask for light use: LeadAI looks each city up once and keeps the result.

Before using contact data for marketing in India, check the DPDP Act and TRAI's NCPR (DND) rules.

### License

MIT
