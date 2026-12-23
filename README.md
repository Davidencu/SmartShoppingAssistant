# SmartShop AI — Your Personal Shopping Assistant

**Tell SmartShop what you want to buy and how much you want to spend. It searches real online shops, reads the product pages, compares price, quality and delivery, and shows you the three best options, ranked by value instead of by who paid for advertising.**

You talk to it the way you would talk to a friend who is good at shopping:

> *"I need a fridge under 2000 RON"*
> *"Sony noise-cancelling headphones, max 1500 lei"*
> *"Find me something cheaper"*

If something important is missing (your budget, or what you will use a laptop for), it asks. Then it does the tedious part for you: searching, opening dozens of pages, checking stock and shipping, and comparing everything side by side.

| | |
|---|---|
| **What it is** | A chat-based shopping assistant: a website (Next.js) plus a server (Python / FastAPI) |
| **Status** | Working prototype. It finds and ranks products; it does **not** buy them for you |
| **Best coverage** | Romania. 28 countries plus worldwide shops are supported |
| **Languages** | You can write in most languages. Live progress messages are translated into 9 (EN, RO, DE, FR, IT, ES, PL, NL, PT) |
| **Login** | Passkeys (fingerprint, face or device PIN). No passwords |
| **License** | GNU GPL v3 (see [License](#license)) |

---

## Who Should Read What

| You are… | Start here |
|---|---|
| **A shopper** who just wants to use it | [Using SmartShop](#using-smartshop), then the [FAQ](#faq-for-shoppers) |
| **Curious** how it picks products | [How a Search Works](#how-a-search-works) and [How Products Are Scored](#how-products-are-scored) |
| **A developer** who wants to run or change it | [Quick Start](#quick-start), [Architecture](#architecture), [Development Guide](#development-guide) |
| **Deploying or paying for it** | [Deployment](#deployment), [Settings](#settings), [Costs](#costs), [Security and Privacy](#security-and-privacy) |
| **Something is broken** | [Troubleshooting](#troubleshooting) |
| **Unsure what a word means** | [Glossary](#glossary) |

---

## Table of Contents

1. [What SmartShop Can Do Today](#what-smartshop-can-do-today)
2. [Quick Start](#quick-start)
3. [Using SmartShop](#using-smartshop)
4. [How a Search Works](#how-a-search-works)
5. [Architecture](#architecture)
6. [Technologies](#technologies)
7. [Logging In](#logging-in)
8. [How Shops Are Chosen](#how-shops-are-chosen)
9. [How SmartShop Reads Shop Websites](#how-smartshop-reads-shop-websites)
10. [How Products Are Scored](#how-products-are-scored)
11. [Memory and Speed](#memory-and-speed)
12. [The AI Models](#the-ai-models)
13. [The Website](#the-website)
14. [API Reference](#api-reference)
15. [Database](#database)
16. [Project Structure](#project-structure)
17. [Running It Locally](#running-it-locally)
18. [Settings](#settings)
19. [Deployment](#deployment)
20. [Costs](#costs)
21. [Security and Privacy](#security-and-privacy)
22. [Testing](#testing)
23. [Development Guide](#development-guide)
24. [Troubleshooting](#troubleshooting)
25. [Known Limitations](#known-limitations)
26. [Roadmap](#roadmap)
27. [Design Rules](#design-rules)
28. [License](#license)
29. [Glossary](#glossary)

---

## What SmartShop Can Do Today

**Working**

- **Chat-based search.** Describe what you want in plain language.
- **Follow-up questions.** If the budget (or, for complex products, the use case) is missing, it asks before searching.
- **Real shop results.** It reads real product pages from real shops. Nothing is invented.
- **Top 3 picks.** Three product cards with price, a value score, a short explanation and a link to the shop.
- **Refining.** Say "cheaper", "a different brand", or press "Not satisfied?" and it searches again with that in mind.
- **Local first.** It prefers shops in your country and only widens to worldwide shops when nothing local fits.
- **The right kind of shop.** A fridge search goes to appliance shops, not to perfume or toy shops.
- **Photos.** You can attach a photo of a product to describe what you mean.
- **Passwordless login** with a passkey.
- **Search history** (your last 50 conversations) and **dark mode**.

**Not built**

- **Buying for you.** The original idea was for the AI to complete the purchase. That does not exist. A product card links to the shop's own page, where you buy it yourself.
- **Paid plans or subscriptions.** None. The code has no billing.

---

## Quick Start

For developers who want it running in a few minutes. Details are in [Running It Locally](#running-it-locally) and [Settings](#settings).

```bash
# 1. Database: create a Supabase project, then apply the migrations
npx supabase link --project-ref <your-project-ref>
npx supabase db push

# 2. Server
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
#   create backend/.env  (copy the template in "Settings")
uvicorn main:app --reload                 # http://localhost:8000  (API docs: /docs)

# 3. Website (new terminal)
cd frontend
npm install
echo "NEXT_PUBLIC_API_URL=http://localhost:8000" > .env.local
npm run dev                               # http://localhost:3000
```

Run the fast tests (no internet, no API keys needed):

```bash
cd backend  && python -m pytest -m "not live" -q
cd frontend && npm test
```

---

## Using SmartShop

### Create an account

1. Open the website and choose **Create account**.
2. Enter your **email**, **phone number** (pick the country code, then the digits), **city** and **country**. State/county is optional. Write the country in English ("Romania", "Germany") so SmartShop can find shops near you.
3. Open the **confirmation email** and click the link. It brings you back to SmartShop.
4. Your device asks for your **fingerprint, face or PIN**. This creates a *passkey*. Use a browser and device that support passkeys.
5. You are in and stay signed in for 24 hours.

### Sign in

Type your email, then confirm with your fingerprint, face or PIN. There is no password to remember or leak.

### Search

Type what you want in your own words. Good messages usually contain three things:

| What | Example |
|---|---|
| The product | "washing machine", "running shoes size 42", "laptop for video editing" |
| Your budget and currency | "under 2500 lei", "max 300 EUR" |
| What matters to you (optional) | "Samsung", "quiet", "for gaming", "no frost" |

Examples that work well:

- *"I need a fridge with freezer, up to 2500 lei"*
- *"Noise-cancelling headphones for commuting, 1000 RON max"*
- *"Nike Air Max size 42 under 500 RON"*

If something important is missing, SmartShop asks one question. For complex products (laptops, phones, TVs, fridges, washing machines…) it asks how you will use the item, because a gaming laptop and an office laptop are very different purchases.

### Read the results

Each card shows:

- the product name, price and the shop's link (**View Product**, which opens the shop in a new tab),
- a **value score** from 0 to 100: green is 80 and above, yellow 60 to 79, red below 60,
- four bars: **cost**, **quality**, **delivery**, **trust**,
- a short explanation of *why* it ranked where it did (tap to expand).

A score of **40 on a bar means "we couldn't find that information"**, not "bad". It is common for delivery, because many shops don't publish delivery times in a machine-readable way.

### Improve the results

- Say what to change: *"cheaper"*, *"a different brand"*, *"only new, not refurbished"*.
- Press **Not satisfied? Tell me what to improve** under the results. SmartShop remembers which products you rejected and won't show them again.
- Ask for worldwide results: *"search worldwide"*.
- Open **History** in the top bar to see earlier searches.

### FAQ for shoppers

**Does SmartShop sell things?** No. It finds and ranks products. You buy on the shop's website.

**Does it ask for my card?** Never. SmartShop has no payment features.

**Are the results sponsored?** No. There is no paid placement anywhere in the code. The ranking comes from fixed rules based on price, reviews, delivery and the shop.

**Why did I get only one or two products?** Pages are removed when they are out of stock, far over budget, not a single product page, or not the type of product you asked for. Try a slightly higher budget or a broader description.

**Why are some delivery scores 40 or 50?** The shop's page didn't state a delivery time. SmartShop treats missing information as "unknown", not "bad".

**Why does it say prices are "in RON" when the shop uses euros?** SmartShop converts roughly to your budget's currency only to compare with your budget. The card shows the shop's own price and currency.

**Which countries work?** 28 countries plus worldwide shops. Coverage is strongest in Romania, where most specialty shops are listed.

**Is my data shared?** Your search text goes to the AI and search providers (see [Security and Privacy](#security-and-privacy)). Your phone number and email are never sent to them.

---

## How a Search Works

This is the journey of one message such as *"fridge under 2000 RON"*. It usually takes 5 to 15 seconds. While it runs, the screen shows live updates like *"Searching for products…"*, so you are never staring at a blank page.

```
 You type a message
        │
        ▼
 ① Understand the request ......... What do you want? What budget? Which kind of shop sells it?
        │
        ├── Just chatting, or something is missing? → reply or ask one question, stop here
        ▼
 ② Check the search memory ........ Did someone in your country ask almost the same thing recently?
        │
        ├── Yes → show those results at once, stop here
        ▼
 ③ Ask the community .............. What do reviewers and forums recommend?
        │
        ▼
 ④ Find product pages ............. Web search, only in shops that sell this kind of product
        │
        ▼
 ⑤ Read the pages ................. Download each page; read price, stock, rating, delivery
        │
        ▼
 ⑥ Score and rank ................. Fixed rules score every product; keep the best 3
        │
        ▼
 ⑦ Double-check ................... Are these really fridges, not fridge magnets?
        │
        ▼
 You see 3 product cards
```

### ① Understanding the request

An AI model reads the whole conversation and works out:

- **What kind of message it is:** small talk ("hello"), missing information ("I want a laptop" with no budget), or ready to search.
- **The details:** product type, budget, currency, preferences ("Samsung", "for gaming", "size 42").
- **Search words in the local language.** Romanian shops are searched for *"frigider"*, not *"fridge"*, because that is what their pages say.
- **Which kind of shop sells it.** A fridge comes from an appliance shop. See [How Shops Are Chosen](#how-shops-are-chosen).
- **Specific models worth checking.** For example, real fridge models that fit the budget.
- **Whether you are refining.** "Cheaper" means: reuse the last search with a lower budget.

### ② Checking the search memory

If someone in the same country searched for nearly the same thing in the last **6 hours**, SmartShop shows those results straight away. It understands that *"ASUS laptop under 3000 RON"* and *"ASUS laptop max 3000 lei"* mean the same thing. The memory is skipped when you ask for something cheaper or reject the previous results.

### ③ Asking the community

At the same time as the main search, an AI looks up what reviewers, forums and Reddit recommend. The advice is shown to you while you wait, and products the community likes get a small score boost.

### ④ Finding product pages

> When a SerpApi key is set, this step is first tried through the [Product Catalog](#the-product-catalog). What follows is the scraper pipeline, used when there is no key, no quota left, or the catalog finds nothing.

SmartShop asks a search engine built for AI tools (Tavily) for product pages, **only on shops that sell your kind of product**. It searches two groups of shops **at the same time** and ranks everything together:

1. **Specialty shops** in your country, plus specialty shops that ship worldwide. Their pages are easier to read and they often stock things the big shops don't.
2. **Big shops** in your country (eMAG, Altex, Flanco…), which have far more stock. At most 18 of their pages are downloaded per search, to keep proxy costs predictable.

If neither group gives a usable product, it falls back to a third group: **big shops worldwide** (Amazon, eBay…). You are told when this happens.

Because the two groups are ranked together, big shops usually win on score. One of the three result slots is kept for a specialty shop whenever its best product scores within 10 points of the third-best result. If one group fails or finds nothing, the other still produces results.

Pages that clearly aren't one product (category pages, search results, blog posts) are discarded before anything is downloaded. If the search names specific models (for example "Sony WH-CH720N"), those are searched one by one, because a model name leads to the product page while a general term leads to a category page.

### ⑤ Reading the pages

Each product page is downloaded and the useful facts are pulled out: price, currency, stock, star rating, number of reviews, brand, delivery time, shipping cost. Out-of-stock and over-budget pages are removed, and the 10 pages with the most information move on. The AI's suggested minimum price is only a hint: if it leaves fewer than three products, it is halved. See [How SmartShop Reads Shop Websites](#how-smartshop-reads-shop-websites).

### ⑥ Scoring and ranking

Every remaining product is scored on value for money, quality, delivery and seller trust by **fixed rules in plain code**, from the facts read in step ⑤. No AI is involved, so scoring is free, instant and gives the same answer every time. See [How Products Are Scored](#how-products-are-scored).

### ⑦ Double-checking

A second AI model looks at the best 8 scored products and removes anything that isn't the type of product you asked for (for example a fridge *filter* when you wanted a fridge). **A rejected product is replaced by the next best approved one**, so you still get three results whenever three good candidates exist. If that model is unavailable, the check is skipped and the top three are kept.

### If nothing is found

You never get an empty error page. SmartShop either widens the search (local → worldwide) or explains why nothing fit and suggests what to change, such as raising the budget a little.

---

## Architecture

```
┌──────────────────────────────┐
│ Browser: Next.js website     │   keeps your login token and the open chat
└──────────────┬───────────────┘
               │  HTTPS
               │  • normal JSON requests: login, history
               │  • one long-lived stream (Server-Sent Events) per search
               ▼
┌────────────────────────────────────────────────────────────────────────┐
│ FastAPI server (Python)                                                │
│                                                                        │
│  routers/auth.py     registration, passkey login, tokens, admin check  │
│  routers/search.py   the search pipeline (steps ①–⑦) + history         │
│                                                                        │
│  services/                                                             │
│    openai_router ─────────► OpenAI      understand message, check picks│
│    gemini_service ────────► Google      backup understanding, research,│
│                                         embeddings, "nothing found"    │
│    tavily_service ────────► Tavily      find product pages             │
│    scraper_service ───────► shop sites  direct → proxy → web archive   │
│    jsonld_service           reads price/rating/stock out of a page     │
│    scoring_service          fixed scoring rules (pure Python)          │
│    retailers_service        which shops to use (country/tier/category) │
│    cache_service            6-hour search memory                       │
│    shop_policy_cache        24-hour shop delivery/return memory        │
│    supabase_service ──────► Supabase    PostgreSQL + pgvector          │
└────────────────────────────────────────────────────────────────────────┘
```

### Where information lives

| Where | What | Survives a server restart? |
|---|---|---|
| **Your browser** | Login token (`localStorage`), the open conversation, the passkey options during sign-up | Token yes, conversation no |
| **Server memory** | Sign-up details and passkey challenges while you register, the shop list (5 min), shop delivery/return rules (24 h) | **No** |
| **Database (Supabase)** | Accounts, passkeys, chat history, search memory, page memory, the shop list, "blocked shops" | Yes |

### How one search request flows

1. The website sends `POST /search/chat` with the conversation and your token.
2. The server looks up your city and country in the database, then returns a **stream** immediately.
3. A background task runs the pipeline and puts progress messages (and finally the result) in a queue. The stream sends them to your browser as they arrive.
4. Slow or blocking work (AI calls, database calls) runs in worker threads so the server stays responsive. Page downloads use a pool of 20 threads and a queue with 12 workers.
5. When the result is ready it is saved in the search memory and your history in the background, so you don't wait for those writes.

### Good to know

- The server keeps sign-up state in memory, so it is designed to run as **one process**. See [Deployment](#deployment).
- Every outside service can fail without breaking a search. See [The AI Models](#the-ai-models) for the fallbacks.

---

## Technologies

### At a glance

| Part | Technology | What it does, in plain words |
|---|---|---|
| **Website** | Next.js 16, React 19, TypeScript | The pages you see and click on |
| **Look and feel** | Tailwind CSS, Lucide icons, next-themes | Styling, icons and dark mode |
| **Server** | Python, FastAPI, Uvicorn | Runs every search and login |
| **Database** | Supabase (PostgreSQL + pgvector) | Accounts, history, shop list, saved results |
| **Understanding requests** | OpenAI `gpt-4o-mini` | Reads your message; double-checks the picks |
| **Research and backup** | Google Gemini 2.5 Flash | Community picks, "nothing found" help, backup for OpenAI |
| **Search memory** | Gemini Embedding 001 | Turns a search into numbers so similar searches match |
| **Scoring** | Python rules (`scoring_service.py`) | Scores products with no AI call |
| **Finding pages** | Tavily | A web search engine made for AI tools |
| **Reading pages** | curl_cffi, BeautifulSoup, lxml | Downloads pages and extracts prices and facts |
| **Getting past blocks** | IPRoyal residential proxy (optional) | A backup route for shops that block bots |
| **Login** | Passkeys (WebAuthn), email link, JWT | Fingerprint/face login with a 24-hour token |
| **Testing** | pytest, Jest, React Testing Library | Automatic checks |

<details>
<summary><b>Full list of libraries</b></summary>

**Website:** Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 3, `next-themes`, `lucide-react`, `@simplewebauthn/browser` (talks to the fingerprint/face sensor), `libphonenumber-js` (phone validation), Jest + React Testing Library.

**Server:** FastAPI, Uvicorn, Pydantic and `pydantic-settings` (data shapes and settings), `python-dotenv`, `supabase` (database client), `webauthn` (passkey verification), `python-jose` (login tokens), `httpx`, `google-genai`, `openai`, `tavily-python`, `curl_cffi` (downloads pages while looking like a real browser), `beautifulsoup4` + `lxml` (read HTML), pytest, `pytest-asyncio`, `pytest-mock`.

</details>

---

## Logging In

SmartShop has **no passwords**. It uses *passkeys*, the same technology as "Sign in with Face ID" in many apps. Your fingerprint or face never leaves your device; the device only proves to the server that it is really you.

**Registering (once):** form → confirmation email → click the link → fingerprint/face → signed in.
**Signing in:** email → fingerprint/face → signed in.
Your session lasts **24 hours**, then you sign in again.

Your city and country are used to find shops near you. No street address or postal code is collected.

<details>
<summary><b>Technical details</b></summary>

- **Registration:** `POST /auth/send-otp` (the server keeps your details in memory and asks Supabase to email a link) → the link opens the site root with `#access_token=…` → `POST /auth/verify-magic` (returns the WebAuthn options) → browser `navigator.credentials.create()` → `POST /auth/passkey/register` (verified with `py-webauthn`; only now are the `profiles` and `passkeys` rows written).
- **Sign-in:** `POST /auth/check-email` → `POST /auth/passkey/challenge` → browser `navigator.credentials.get()` → `POST /auth/passkey/verify`. The signature counter is updated to block replayed logins.
- **Token:** the server issues a 24-hour HS256 JWT. The website stores it in `localStorage` as `smartshop_token` and sends it as `Authorization: Bearer …`.
- **Sign-up state is in server memory.** A server restart between the email and the passkey step makes the user start again.
- `POST /auth/verify-otp` (6-digit code) exists in the server but the website doesn't use it, and on its own it doesn't complete a registration.
- Passkeys only work on `localhost` or over **HTTPS**, and `RP_ID` / `FRONTEND_ORIGIN` must match the site's real domain and origin (see [Settings](#settings)).

</details>

---

## The Product Catalog

Searching the open web for every question gave few usable pages (about 1 in 10 downloaded pages was a valid, in-stock product). So SmartShop now keeps its own **catalog** and only goes looking for products it doesn't know yet. It is on whenever `SERPAPI_API_KEY` is set and migration 013 is applied (`DATA_SOURCE=scraper` turns it off). If anything in it fails, the search quietly falls back to the older scraper pipeline described above.

```
NEW search wording (not in the catalog)
  → 1 SerpApi search (Google Shopping)  → the 3 best-reviewed products
  → 1 SerpApi product lookup each       → the shops' own product-page links
  → the scraper reads each shop page    → real price, stock, barcode (GTIN)
  → everything is saved to the catalog  → scored and shown as usual

KNOWN search wording (same words or the same meaning, within 7 days)
  → read its products from the catalog                  (0 SerpApi calls)
  → re-read only the shop pages older than 6 hours      (scraper, no API call)
  → scored and shown as usual

BACKGROUND (every 30 minutes, scraper only)
  → re-read the 20 offers that are due (24 h since last check, recently shown first)
  → update price and stock, add a price-history row when either changed
  → an offer that fails 3 checks in a row is switched off
```

**What it costs.** A new search wording uses about 4 SerpApi calls (1 search + 3 product lookups); a known one uses none. Every call is counted in `api_usage`, and once `SERPAPI_MONTHLY_LIMIT` (default 240, matching the free 250) is reached, or if the counter can't be read, no call is made and the scraper pipeline answers instead.

**How the same search is recognised.** The wording is normalised (lower case, no diacritics, budget words and "buy" removed), so "Căști ANC sub 800 lei" and "casti anc" are the same key. A different wording with the same meaning is matched by its embedding (similarity above 0.92, same country).

**Honesty about prices.** When a shop page can't be read right now (blocked, timed out), the offer is still shown with Google's price, and its explanation says the price comes from Google Shopping and wasn't checked on the shop's page.

**What it stores for later.** Every product has its title, image, shop links, price history and, when a shop page publishes it, its barcode. That is the dataset for the planned product-matching model (same product in different shops).

**Limits.**
- It needs the SerpApi key, and a country SmartShop knows. Searches "anywhere in the world" skip the catalog.
- Shops in the catalog are only those in `supported_retailers`; a product sold only elsewhere is dropped.
- Check SerpApi's and Google's terms before keeping their results in your own database for a public service.

---

## How Shops Are Chosen

SmartShop keeps a list of several hundred online shops in the database (table `supported_retailers`). Each shop has these labels:

| Label | Meaning | Example |
|---|---|---|
| **Country** | Where the shop sells, or `GLOBAL` for shops that ship worldwide | `RO`, `DE`, `GLOBAL` |
| **Tier** | `niche` = specialty or mid-sized shop. `mainstream` = big marketplace | pcgarage.ro is niche, emag.ro is mainstream |
| **Category** | What it sells; a shop can have several | altex.ro = electronics + appliances |
| **Needs proxy** | Whether it blocks automated visitors | Amazon = yes |
| **Active** | Switch a shop off without deleting it | |

### Why categories matter

Without categories, a fridge search would also go to perfume and toy shops, because they are "specialty shops in Romania" too. That wasted time and money and returned nonsense like baby teethers. Now the AI decides that a fridge is sold by `appliances` shops, and **only shops tagged with that category are searched**.

A shop is used when **all** of these are true:

1. It sells in your country (or worldwide, during the worldwide step).
2. It has the right tier for the current step (specialty first, then big shops).
3. It sells the kind of product you asked for, **or** it is a general shop that sells everything (eMAG, Amazon, eBay).

If the AI can't tell which category a product belongs to, every shop is searched.

### The categories

| Category | Typical products |
|---|---|
| `electronics` | laptops, phones, TVs, headphones, cameras |
| `appliances` | fridges, washing machines, vacuum cleaners, coffee machines |
| `gaming` | consoles, video games, gaming accessories |
| `fashion` | clothes, shoes, watches, bags |
| `beauty` | perfume, make-up, skincare |
| `health` | vitamins, supplements, pharmacy products |
| `sports` | sports equipment and sportswear |
| `cycling` | bikes and bike parts |
| `outdoor` | camping, hiking, fishing |
| `books` | books |
| `home` | furniture, bedding, decorations |
| `diy` | tools, paint, garden, building materials |
| `pets` | pet food and supplies |
| `toys` | toys and board games |
| `baby` | strollers, baby bottles, baby care |
| `music` | instruments and studio gear |
| `auto` | car parts and accessories |
| `general` | marketplaces and department stores that sell everything (always included) |

Adding a shop needs **no code change**. See [Development Guide](#development-guide).

---

## How SmartShop Reads Shop Websites

Reading a shop's page automatically is called **scraping**. Many shops dislike it and block automated visitors. For each page SmartShop tries up to three ways, and stops at the first that works:

```
 ① Visit directly ............ free; works for most small and mid-sized shops
        │ blocked?
        ▼
 ② Visit through a proxy ..... a home internet connection; costs money; optional
        │ still blocked?
        ▼
 ③ Use a saved copy .......... the Internet Archive; rarely has recent product pages
```

**It learns.** When a shop blocks the direct visit, SmartShop remembers it (table `hostile_domains`) and goes straight to the proxy next time, even after a restart.

**It behaves like a normal visitor**, which reduces blocking:

- It looks like one of six real versions of Chrome or Edge, always the *same* one for the same shop (a real person doesn't change browsers between clicks).
- It announces the shop's language (Romanian for `.ro`, German for `.de`, and so on for 21 countries).
- It sends the shop's own address as the "previous page", like a real visitor clicking around.
- After a "too many requests" reply it waits 2 to 4 seconds and retries once. After "forbidden" it waits and retries once as a different browser version.

**It spots fake pages.** Some shops return an almost empty page instead of an error. Suspiciously small pages with no product data count as blocked.

**It reads facts reliably.** Most shops hide a tidy summary of the product inside the page for Google (price, stock, rating, brand). SmartShop reads that first, which is far more dependable than guessing a price from marketing text. It also checks other common hidden data and looks for an active "Add to cart" button.

**It understands "out of stock" in 20+ languages**, so sold-out products are removed before scoring.

**What still doesn't work:**

- Shops that only show products after running their own code in a browser (carturesti.ro, for example). SmartShop doesn't run a real browser, so those pages come back empty.
- Shops that block both direct visits and the proxy (notino.ro, vexio.ro and eMAG's mobile site have done this in testing). They are skipped.

<details>
<summary><b>Technical details</b></summary>

- **Fetching:** `curl_cffi` with six impersonation profiles (`chrome131`, `chrome124`, `chrome120`, `chrome116`, `chrome110`, `edge101`), chosen per domain by an MD5 hash, with hand-picked overrides for some sites. Timeouts: 5 s connect + 10 s read directly, 8 s + 15 s through the proxy, 8 s for the archive.
- **Escalation to the proxy:** HTTP 403, 429 or 503, or a soft block (under 5 KB, or 5 to 15 KB with no JSON-LD / `__NEXT_DATA__` / Vue state). Shops with `requires_proxy = TRUE` or listed in `hostile_domains` skip the direct attempt. Other statuses (for example eMAG's 511) are treated as final.
- **Proxy:** IPRoyal (`geo.iproyal.com:12321`). The country and a random session are put in the *password* (`password_country-ro_session-xxxx_lifetime-10m`), so every request gets a fresh exit IP in the shop's country. Anything already after `_country-` in `PROXY_PASSWORD` is replaced. Without proxy settings, a blocked page is simply marked blocked. A failed proxy visit is logged with its real reason (`proxy_http_407`, `proxy_timeout`, ...).
- **Page-type check** (`services/page_type.py`): after download, a page is classed as `product` (Schema.org Product, `og:type` product, or Product microdata), `listing` (ItemList / CollectionPage, or 15+ prices with no Product data), `other` (no Product data, no price, `og:type` website or article) or `unknown`. Listing and other pages are never shown as products. The result is stored in the page's `jsonld` field, so it is also saved in `scrape_cache`.
- **Listing expansion:** when a search hit turns out to be a listing page, up to 3 product links from it (8 in total per search) are downloaded and judged instead. Links come from the page's ItemList data first, then from links that carry a product prefix or ID. One level only.
- **Product-page filter:** `is_likely_product_url()` rejects category, search, filter, blog and account URLs with a multilingual pattern list. It accepts URLs with a SKU/ID, a CMS product prefix (`/products/`, `/pd/`, `/dp/`, `/p/1234`), or enough path depth and a descriptive slug. A two-word slug with no digit (`/casti-telefon/audio-technica`) is rejected as a likely category or brand page.
- **Extraction:** `extract_jsonld_facts` (Schema.org JSON-LD and microdata) and `extract_bs4_facts` (Open Graph tags, `itemprop`, `aria-label` star ratings, `data-price`). JSON-LD wins when they disagree.
- **Buy buttons:** forms are reduced to the text of their *enabled* buttons. Disabled "Add to cart" buttons count as an out-of-stock signal.
- **Delivery and returns:** delivery time and shipping cost come from the page's structured data when present. Once per shop the scraper also finds the footer's returns page and stores its text for the trust score.

</details>

---

## How Products Are Scored

Every product gets four scores from 0 to 100, combined into one **value score**:

| Score | Weight | What it measures |
|---|---|---|
| **Cost** | 40% | Is it good value for the money? Well under budget is rewarded. |
| **Quality** | 35% | How good is it? Star rating, adjusted for the number of reviews. |
| **Delivery** | 15% | How fast, and is shipping free? |
| **Trust** | 10% | Is the seller known? Is there a fair return policy? |

```
value score = cost × 0.40 + quality × 0.35 + delivery × 0.15 + trust × 0.10
```

How to read a score:

- **40** means "no information found". It is *unknown*, not bad.
- **0** means confirmed bad news (for example slightly over budget).
- **100** means confirmed excellent (for example 4.5+ stars with hundreds of reviews, or next-day delivery).

**All four scores come from fixed rules, not from an AI** (`backend/services/scoring_service.py`):

| Score | Rule |
|---|---|
| **Cost** | 100 at or below 70% of your budget, falling steadily to 50 at the budget, 0 between 100% and 120%. Unknown price → 40. Foreign prices are converted roughly into your budget's currency first. |
| **Quality** | The star rating, adjusted for the number of reviews: a few reviews count less than hundreds, so "4.9 from 3 reviews" doesn't beat "4.6 from 900". No rating → 40. |
| **Delivery** | From the page's delivery time: next day 100, up to 3 days 85, up to 5 days 70, longer 55. +10 for free shipping. Unknown → 50 if in stock, else 40. |
| **Trust** | Known big shop 80, known specialty shop 70, unknown shop 40. +20 for a return window of 30+ days, +10 for any return policy. |

- **Ties** go to the product with more reviews, then to the cheaper one.
- **Community picks** (step ③) add up to 10 points to the quality score when the product's name matches a model reviewers recommend.
- **Before scoring**, a product must look buyable: the shop's data says "In Stock", or the page has an active "Add to cart" / "Adaugă în coș" / "In den Warenkorb" style button. Out-of-stock, discontinued and "doesn't ship here" products are removed.
- **Budget:** products up to 20% over budget are kept (a good deal at 2100 RON may be worth it on a 2000 RON budget) but get a cost score of 0 and say so. Above 120% they are removed.
- **"Find me something cheaper"** sets the new budget to 80% of the cheapest price you were just shown (cheapest 1600 RON → new limit 1280 RON).
- **The explanation on each card** is written from the same facts (in English or Romanian; other languages fall back to English).

Because these are plain rules, scoring costs nothing, takes no time, works when the AI services are down, and always gives the same result for the same pages. To change the behaviour, edit the constants at the top of `scoring_service.py`.

---

## Memory and Speed

SmartShop keeps **three** memories, each for a different job:

| Memory | What it remembers | For how long | Where |
|---|---|---|---|
| **Search memory** | The finished top-3 of a search. A new search with the same meaning **in the same country** returns it instantly. | 6 hours | Database |
| **Page memory** | Product pages already downloaded, so popular products aren't downloaded again and again. | 24 hours | Database |
| **Shop rules memory** | Each shop's delivery-policy link and return-policy text. | 24 hours | Server memory |

Searches are matched by meaning (92% similarity), not exact wording, and by country: someone in Germany is never shown results saved for Romania, because shops, prices and delivery differ.

Other things that keep it quick:

| Technique | In plain words |
|---|---|
| **Priority queue** | Live user searches go first with no delay. Background work waits politely so shops aren't overloaded. |
| **Parallel work** | Pages are downloaded side by side (12 at a time). Community research runs while the main search runs. |
| **Shop list memory** | The shop list is reloaded from the database every 5 minutes, not on every search. If the database is down it retries after 30 seconds. |

<details>
<summary><b>Technical details</b></summary>

- **Search memory:** `cache_service` stores 768-dimension Gemini embeddings in `search_cache` and looks them up with the `find_similar_search` SQL function (cosine similarity ≥ 0.92, same country, same category, compatible budget, not expired). It is skipped when `excluded_urls` is set or `is_refinement` is true. If migration `012` isn't applied, lookups fail closed (no hit) rather than risk serving another country's results.
- **Page memory:** `scrape_urls` makes **one** batch query against `scrape_cache` for all candidate URLs, uses the hits as they are, downloads only the misses, and writes fresh pages back in the background. If the database is unreachable every page is simply downloaded live.
- **Shop rules memory:** `services/shop_policy_cache.py`, at most 500 shops, entries expire after 24 h so a failed lookup is retried the next day.
- **Queue:** `ScraperScheduler`, an `asyncio.PriorityQueue` with 12 workers. Delay after each task: P1 user request 0 s, P2 retry 0.5 s, P3 prefetch 1 s, P4 cache refresh 2 s, P5 background 3 s. Only P1 is used by live searches.
- Admins can wipe all three memories with `POST /search/admin/clear-cache` (emails listed in `ADMIN_EMAILS` only).

</details>

---

## The AI Models

SmartShop uses models from two companies, so one outage doesn't stop the app. Scoring uses no AI at all.

| Job | Main | If it fails |
|---|---|---|
| Understand your message | OpenAI `gpt-4o-mini` | Gemini 2.5 Flash, using the exact same instructions |
| Double-check the top picks | OpenAI `gpt-4o-mini` | Skipped; the ranked picks are kept |
| Community recommendations | Gemini 2.5 Flash (with Google Search) | Skipped |
| Explain why nothing was found | Gemini 2.5 Flash | A ready-made generic message |
| Search memory (embeddings) | Gemini Embedding 001 | Search memory switched off for that search |
| Score and rank products | **No AI**: fixed rules in Python | n/a |

If **both** OpenAI and Gemini are unavailable when understanding a message, SmartShop asks you to try again in a few seconds. If no OpenAI key is configured, Gemini does all the understanding on its own and the final double-check is skipped.

---

## The Website

### Pages

| Address | Who can see it | What it is |
|---|---|---|
| `/` | Everyone | Sends you to the dashboard (signed in) or login. Also receives the confirmation-email link. |
| `/login` | Everyone | Email, then fingerprint/face |
| `/register` | Everyone | Create an account |
| `/verify` | Everyone | "Check your email" screen with a resend button |
| `/register/passkey` | After the email link | Set up your fingerprint/face login |
| `/dashboard` | Signed in | The chat where you search |
| `/history` | Signed in | Your last 50 conversations |

### The chat

- **Live progress messages** while searching.
- **Typing indicator** while waiting.
- **Photo upload.** Attached photos are shrunk on your device before sending.
- **Not satisfied?** Under the latest results. It searches again and skips the products you already saw.
- The whole conversation is sent with each message, so "cheaper" or "in black" work as follow-ups.

### Product cards

- Full product name and price, value-score badge (green 80+, yellow 60–79, red below 60).
- Four colored bars: cost, quality, delivery, trust.
- The explanation, shortened to 3 lines with an expand button.
- **View Product** opens the shop's page; you buy there.

### Other

- **Dark mode** toggle in the top bar, remembered between visits.
- **Sign out** removes the token from your browser.

---

## API Reference

The server also publishes interactive docs at `/docs` (FastAPI's built-in page). Base URL locally: `http://localhost:8000`.

| Method and path | Needs login | What it does |
|---|---|---|
| `GET /` | No | Health check → `{"status": "ok"}` |
| `POST /auth/check-email` | No | `{email}` → `{exists}` |
| `POST /auth/send-otp` | No | Start registration. Body: `{email, phone, city, state?, country}`. `phone` must be international, e.g. `+40712345678`. `409` if the email is already registered. |
| `POST /auth/verify-magic` | No | `{access_token}` from the email link → `{user_id, email, options}` (passkey creation options) |
| `POST /auth/passkey/register` | No | `{email, credential}` → `{token}` |
| `POST /auth/passkey/challenge` | No | `{email}` → `{options}` (sign-in options) |
| `POST /auth/passkey/verify` | No | `{email, credential}` → `{token}` |
| `POST /auth/verify-otp` | No | Unused by the website (see [Logging In](#logging-in)) |
| `POST /search/chat` | Yes | Run a search. **Streams** Server-Sent Events (below) |
| `GET /search/history` | Yes | `{entries: [...]}`, your last 50 turns, newest first |
| `POST /search/admin/clear-cache` | Admin | Wipe the three memories. `403` unless your email is in `ADMIN_EMAILS` |

Send the token as `Authorization: Bearer <token>`. A missing or expired token gives `401`.

### The chat stream

Request body:

```json
{
  "messages": [
    {"role": "user", "content": "frigider sub 2500 lei cu congelator"}
  ],
  "excluded_urls": []
}
```

`messages` is the whole conversation (`role` is `user` or `assistant`; a user message may also carry `image_base64`, a WebP image). `excluded_urls` lists products the user rejected.

The response is a stream of lines `data: {json}` separated by blank lines. There are three event types:

```
data: {"type": "status", "message": "Verificăm cache-ul..."}

data: {"type": "result", "data": { ...ChatResponse... }}

data: {"type": "error", "message": "..."}
```

A `ChatResponse`:

```json
{
  "intent": "SEARCH",
  "reply": "Iată cele mai bune produse clasate după scorul de valoare:",
  "products": [{
    "rank": 1,
    "title": "Frigider Arctic AK60366M40NFMT",
    "url": "https://emag.ro/frigider-arctic-123456",
    "price": 1999.0, "currency": "RON", "image_url": null,
    "scores": {"cost_efficiency": 90.0, "quality_confidence": 80.0, "logistics": 75.0, "trust": 85.0},
    "value_score": 84.5,
    "reasoning": "…"
  }],
  "collected_params": {"category": "Frigider", "budget": "sub 2500 lei", "budget_max": 2500.0,
                       "budget_currency": "RON", "preference": "congelator inclus"},
  "from_cache": true,
  "fallback_message": null
}
```

`intent` is `CHAT` (small talk), `CLARIFY` (a question for you; `products` is empty) or `SEARCH`. `fallback_message` is set when results came from worldwide shops because nothing local fit.

This format is locked by a test on both sides (`backend/tests/mock/test_sse_contract.py` and `frontend/__tests__/api/sendChatMessage.contract.test.ts`), so the server and website can't drift apart unnoticed.

---

## Database

All data lives in Supabase (PostgreSQL). Only the server is meant to read or write it; the website never talks to the database directly. The server uses the service-role key.

> **Access control gap.** Row Level Security protects the tables that hold user data (`profiles`, `passkeys`, `chat_history`, `search_cache`): the public anon key sees nothing in them. It is **not** enabled on `scrape_cache` and `hostile_domains`, and the policy on `supported_retailers` allows everyone, so anyone holding the (public) anon key can read those three tables, and should be assumed able to change them. They contain no personal data, but forged cache rows could show wrong prices. See [Security and Privacy](#security-and-privacy) and the [Roadmap](#roadmap).

| Table | What it stores |
|---|---|
| `profiles` | Email, phone, city, state (optional), country |
| `passkeys` | The public half of each passkey (never your fingerprint or face), plus a use counter |
| `chat_history` | Your messages and the results you were shown (whether a photo was attached, not the photo) |
| `search_cache` | Recent finished searches, matched by meaning and country, 6 hours |
| `scrape_cache` | Recently downloaded product pages, 24 hours |
| `hostile_domains` | Shops that blocked direct visits, so the proxy is used next time |
| `supported_retailers` | The shop list: country, tier, categories, proxy flag, active flag |
| `catalog_products` | One row per real product found through SerpApi: Google product id, title, image, barcode (GTIN) when a shop page shows one |
| `catalog_offers` | One row per product per shop page: the shop's own link, price, stock, rating, whether the shop page itself was read (`verified`), last check, failed checks |
| `catalog_price_history` | A row each time an offer's price or stock changes |
| `catalog_queries` | Search wordings that already have catalog entries, with their meaning (embedding), so a similar search later needs no SerpApi call |
| `api_usage` | How many SerpApi calls were made this month (the spending guard) |

The five `catalog_*` and `api_usage` tables have Row Level Security on with no policies: only the server can read or write them.

### Migrations (database changes), in order

Files live in `supabase/migrations/` and must be applied in number order.

| File | What it does |
|---|---|
| `001_initial_schema.sql` | Creates `profiles` and `passkeys` |
| `003_search_cache.sql` | Search memory (with pgvector) and `chat_history` |
| `004_simplify_profiles.sql` | Removes street address and postal code |
| `005_supported_retailers.sql` | The shop list and the first 100+ shops |
| `006_scrape_cache.sql` | Page memory and the "blocked shops" list |
| `007_drop_plan_columns.sql` | Removes old paid-plan columns |
| `008_retailer_tiers.sql` | Specialty / big-shop tier |
| `009_niche_retailer_expansion.sql` | Many more specialty shops |
| `010_modify_certain_domain_flags.sql` | Marks strongly protected shops as "needs proxy" |
| `011_retailer_categories.sql` | Shop **categories**, tags every known shop, adds 33 Romanian shops |
| `012_search_cache_country.sql` | Makes the search memory country-aware |
| `013_catalog.sql` | The product catalog, price history, query memory and SerpApi usage counter (see [The Product Catalog](#the-product-catalog)) |

There is no `002`; the numbering simply skips it. To apply new migrations: `npx supabase db push` (preview first with `--dry-run`).

---

## Project Structure

```
SmartShoppingAssistant/
├── README.md                      This file
├── CLAUDE.md                      Early design notes. Outdated: describes billing and checkout that were never built
├── LICENSE                        GNU GPL v3
│
├── backend/                       The server (Python)
│   ├── main.py                    Starts the app, CORS, loads the shop list on startup
│   ├── requirements.txt           Python packages
│   ├── live_pipeline_test.py      Runs 5 real searches with detailed logs (costs API credits)
│   ├── core/config.py             Reads settings from backend/.env
│   ├── models/                    Data shapes: chat/products (search.py), login (user.py)
│   ├── routers/
│   │   ├── auth.py                Registration, passkeys, tokens, admin check
│   │   └── search.py              The search pipeline (①–⑦), history, cache clearing
│   ├── services/
│   │   ├── openai_router.py       OpenAI: understand messages, double-check picks
│   │   ├── gemini_service.py      Gemini: backup understanding, research, embeddings,
│   │   │                            "nothing found" text; holds the shared prompt
│   │   ├── tavily_service.py      Finds product pages
│   │   ├── scraper_service.py     Downloads pages, spots blocks, filters non-product URLs, queue
│   │   ├── jsonld_service.py      Reads price/stock/rating out of a page
│   │   ├── scoring_service.py     Fixed scoring and ranking rules (no AI)
│   │   ├── retailers_service.py   Picks shops by country, tier and category
│   │   ├── cache_service.py       6-hour search memory; "clear all caches"
│   │   ├── shop_policy_cache.py   24-hour shop delivery/return memory
│   │   ├── supabase_service.py    Database connection
│   │   └── logistics_data.py      Old shipping table, no longer used
│   └── tests/
│       ├── mock/                  Fast tests with every outside service faked
│       ├── live/                  Slow tests against real services (cost credits)
│       └── test_*.py              Login, registration, scraper and proxy tests
│
├── frontend/                      The website (Next.js)
│   ├── app/                       Pages: (auth) login/register/verify, (dashboard) chat/history
│   ├── components/                auth/ forms and passkey setup, chat/ window and cards
│   ├── lib/                       api.ts (talks to the server), webauthn.ts, imageCompressor.ts
│   └── __tests__/                 Website tests, including the stream contract fixture
│
├── supabase/migrations/           Database changes, applied in order
└── cloudflare-worker/             Old proxy code, no longer used
```

The repository root also holds the original specification and documentation files (`.pdf`, `.docx`, `.odt`) and a diagram. They describe the early design and may not match the current code.

---

## Running It Locally

### What you need

- **Python 3.12 or newer** (tested on 3.13 and 3.14) and **Node.js 20 or newer**
- A **Supabase** project (the free plan is enough to start)
- API keys for **Gemini**, **Tavily** and, recommended, **OpenAI**
- *(Optional)* IPRoyal proxy details for shops that block direct visits

### 1. Set up the database

```bash
npx supabase login
npx supabase link --project-ref <your-project-ref>
npx supabase db push --dry-run     # shows what would be applied
npx supabase db push               # applies it
```

Or paste each file from `supabase/migrations/` into the Supabase SQL editor, in number order. Migration `003` enables the `vector` extension.

In the Supabase dashboard, under **Authentication → URL Configuration**, set the **Site URL** to your website's address (locally `http://localhost:3000`). The confirmation email's link must land on the site root, and the default "Confirm signup" and "Magic link" email templates (which contain `{{ .ConfirmationURL }}`) must stay in place.

### 2. Start the server

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
# create backend/.env (see Settings)
uvicorn main:app --reload          # http://localhost:8000
```

The server finds `backend/.env` no matter which folder you start it from.

### 3. Start the website

```bash
cd frontend
npm install
echo "NEXT_PUBLIC_API_URL=http://localhost:8000" > .env.local
npm run dev                        # http://localhost:3000
```

Open **http://localhost:3000**, create an account and start chatting.

> Passkeys work on `localhost`. On any other address they need HTTPS.

---

## Settings

Settings and secret keys go in `.env` files. **Never commit them or share them.** They contain keys that cost money if someone else uses them.

### Server: `backend/.env`

```env
# ── Required (the server will not start without these) ─────────────────────
SUPABASE_URL=https://<your-project>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=...      # full database access — keep secret
SUPABASE_ANON_KEY=...
GEMINI_API_KEY=...
TAVILY_API_KEY=...
JWT_SECRET=...                     # long random text, 32+ characters

# ── Recommended ────────────────────────────────────────────────────────────
OPENAI_API_KEY=...                 # without it Gemini does all the understanding
                                   # and the final double-check is skipped

# ── Needed for a real (non-localhost) site ─────────────────────────────────
RP_ID=localhost                    # your site's domain only, e.g. shop.example.com
RP_NAME=SmartShop Assistant        # name shown when creating a passkey
FRONTEND_ORIGIN=http://localhost:3000   # the website's exact address, with https://
ADMIN_EMAILS=you@example.com       # comma-separated; may clear the memories.
                                   # Empty = nobody (the safe default)

# ── Optional: residential proxy for shops that block direct visits ─────────
PROXY_HOST=geo.iproyal.com
PROXY_PORT=12321
PROXY_USERNAME=...
PROXY_PASSWORD=...

# ── Optional: product catalog (needs migration 013) ────────────────────────
SERPAPI_API_KEY=...                # empty = scraper pipeline only
DATA_SOURCE=auto                   # auto (catalog when a key is set), catalog, scraper
SERPAPI_MONTHLY_LIMIT=240          # no SerpApi calls past this many per month
CATALOG_LOOKUPS_PER_QUERY=3        # product lookups (direct shop links) per new query
CATALOG_QUERY_MAX_AGE_HOURS=168    # a query's products are reused for this long
CATALOG_STALE_AFTER_HOURS=6        # shop pages older than this are re-read when shown
CATALOG_REFRESH_ENABLED=true       # background price and stock refresh
CATALOG_REFRESH_INTERVAL_MINUTES=30
CATALOG_REFRESH_BATCH=20           # offers re-checked per background run
CATALOG_REFRESH_AFTER_HOURS=24     # an offer is due for refresh after this long
```

Unknown variables are ignored, so old ones (`CF_WORKER_*`, `LEMONSQUEEZY_*`) can be deleted.

Generate a good `JWT_SECRET` with: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

### Website: `frontend/.env.local`

```env
NEXT_PUBLIC_API_URL=http://localhost:8000   # where the server lives
```

The website no longer needs any Supabase keys.

---

## Deployment

SmartShop is three parts: the **database** (Supabase), the **server** and the **website**. The server has been deployed on Railway; any host that runs a Python web process works. The website can go on any Next.js host (Vercel is the usual choice).

### Server

| Setting | Value |
|---|---|
| Folder | `backend/` |
| Python | 3.12 or newer |
| Install | `pip install -r requirements.txt` |
| Start | `uvicorn main:app --host 0.0.0.0 --port $PORT` (the repository has no Procfile, so set this in your host's dashboard) |
| Replicas | **1.** Sign-up state is kept in memory (see below) |
| Variables | Everything in [Settings](#settings) |

- Set `FRONTEND_ORIGIN` to the website's exact public address (`https://…`, no trailing slash) and `RP_ID` to its domain. If they don't match, passkeys fail and the browser blocks requests (CORS).
- The chat answer is a **stream**. Make sure your host or proxy doesn't buffer it. The server already sends `X-Accel-Buffering: no`.
- Don't scale to several server copies without first moving the sign-up details and passkey challenges (`_registration_data`, `_challenges` in `routers/auth.py`) into the database or a shared store.

### Website

| Setting | Value |
|---|---|
| Folder | `frontend/` |
| Build | `npm run build` |
| Start | `npm start` (or your host's Next.js support) |
| Variable | `NEXT_PUBLIC_API_URL` = the server's public address, set **before** building |

### Database

1. Create a Supabase project and apply the migrations (see [Running It Locally](#running-it-locally)).
2. Set **Authentication → URL Configuration → Site URL** to the website's address.
3. Put the project URL and keys into the server's variables.

> **Free Supabase projects pause when unused and can eventually be deleted.** If sign-in and search suddenly fail after a quiet period, check the project first. Keep a backup of your data.

### After deploying, check

1. `GET <server>/` returns `{"status": "ok"}`.
2. Create an account, sign in, run a search.
3. `ADMIN_EMAILS` contains your email if you need to clear the memories.
4. Consider the database access gap described under [Security and Privacy](#security-and-privacy) before opening the site to the public.

---

## Costs

SmartShop is built from pay-per-use services. The amounts depend on each provider's current prices and free tiers, so check them before relying on any figure.

| Service | Used for | Called when | If it runs out |
|---|---|---|---|
| **OpenAI** | Understand the message, double-check picks | Every message (1 call), plus 1 per finished search | Gemini takes over understanding; the double-check is skipped |
| **Google Gemini** | Search-memory embeddings, community research, "nothing found" text, backup understanding | 1 embedding + 1 research per fresh search | Search memory off, research skipped, generic "nothing found" text |
| **Tavily** | Finding product pages | 1 to 3 searches per pass; up to 3 passes | No results (this one is essential) |
| **IPRoyal proxy** | Shops that block bots | Only for blocked shops, billed by data | Those shops are skipped |
| **Supabase** | Database | Always | Nothing works (see [Deployment](#deployment)) |

A search answered from the **search memory** costs one understanding call and one embedding. Plain chat or a clarifying question costs one understanding call. Scoring is free.

### Keeping costs low

- Set **monthly spending limits** in the OpenAI and Google consoles.
- Leave the proxy unconfigured unless you need it; it is the least predictable cost.
- Keep the search memory working (it needs Gemini embeddings) since cache hits skip the expensive steps.
- There is **no rate limiting** yet (see [Known Limitations](#known-limitations)). Anyone with an account can run searches, so consider limiting who can register.

---

## Security and Privacy

**What is stored**

| Data | Where | Notes |
|---|---|---|
| Email, phone, city, state, country | `profiles` | No street address or postal code |
| Passkey public key and counter | `passkeys` | Your fingerprint or face is never sent or stored |
| Messages and the results shown | `chat_history` | Whether a photo was attached, **not** the photo |
| Search results and downloaded pages | `search_cache`, `scrape_cache` | Shared between users; contain no personal data |

**Never stored:** passwords (none exist), payment cards (there are no payment features).

**Sent to outside services:** the text of your messages and the conversation go to OpenAI and Google (Gemini) so they can understand it, and your search words go to Tavily. Your **city and country** are added to the AI's instructions so it can suggest local shops. A photo, if you attach one, goes to the AI model. Your email and phone number are **not** sent to any of them.

**Protections in place**

- Passkey login with replay protection; tokens expire after 24 hours.
- The browser may only call the server from the one origin set in `FRONTEND_ORIGIN`.
- The user-data tables (`profiles`, `passkeys`, `chat_history`, `search_cache`) are protected by Row Level Security; the website holds no database keys.
- The cache-clearing endpoint is limited to `ADMIN_EMAILS` and locked when that is empty.

**Things to be aware of**

- **Three tables are open to the public anon key:** `scrape_cache` (downloaded pages), `hostile_domains` and `supported_retailers` (the shop list). A read test with the anon key returned their rows, while the user-data tables returned nothing. Writes were not tested, but with no protection on them you should assume they are possible. The anon key is public by design in Supabase and was shipped with the website in earlier versions. Someone could therefore plant a fake price in the page memory, or add or disable shops. Fix: enable Row Level Security on `scrape_cache` and `hostile_domains`, and restrict the `supported_retailers` policy to the `service_role` (a small new migration). The server uses the service-role key, which bypasses these rules, so nothing in the app would change.
- The login token lives in the browser's `localStorage`, so a cross-site-scripting bug would expose it.
- There is no rate limiting or bot protection on registration and search.
- `/docs` (the interactive API page) is public unless you disable it.
- Database exports such as `data-backup.sql` contain real user data (emails, phone numbers, login sessions). They are git-ignored (`data-backup.*`); keep them out of the repository and delete them when no longer needed.
- Keep `.env` files out of the repository, and rotate any key that was ever shared.

---

## Testing

### Fast tests (no internet, no API keys, a few seconds)

```bash
cd backend
python -m pytest -m "not live" -q          # 260+ tests
cd ../frontend
npm test                                    # 140+ tests
```

Every outside service (AI, search, database, shops) is faked, so these are free and work offline. They cover login and registration, the full search flow with realistic conversations, shop selection by category, the scoring rules, page reading, the three memories, the admin check, fallbacks, and the server↔website stream format.

### Live tests (real services; cost API credits)

```bash
cd backend
python -m pytest -m live tests/live/test_niche_scraper_live.py -v -s   # real shop pages
python -m pytest -m live tests/live/test_search_live.py -v              # real AI + search
python live_pipeline_test.py                                            # 5 full searches, detailed logs
```

Some live tests need an extra switch because they are expensive: `RUN_FULL_PIPELINE_TESTS=1`, `RUN_NICHE_PIPELINE_TESTS=1`, `RUN_NICHE_COMPARISON=1`.

Run backend tests from inside `backend/`.

---

## Development Guide

**Add a shop.** No code change. Add a row, then wait up to 5 minutes (or restart the server):

```sql
INSERT INTO supported_retailers (domain, target_country, requires_proxy, tier, category)
VALUES ('example-shop.ro', 'RO', FALSE, 'niche', '{electronics,appliances}');
```

`target_country` is an ISO code (`RO`, `DE`…) or `GLOBAL`. Use `tier = 'mainstream'` for big marketplaces. Put a new shop in a migration file if you want it to be part of the project.

**Add or rename a category.** Three places must agree: the `valid_category` constraint in the database (new migration), `SHOP_CATEGORIES` in `services/retailers_service.py`, and the category list in the intent prompt (`## Shop Categories` in `services/gemini_service.py`). A test compares the Python and SQL lists, so keep them in step.

**Change how products are scored.** Edit the constants and functions in `services/scoring_service.py` (weights, the 70% / 120% budget thresholds, the review prior, delivery bands). Update `tests/mock/test_scoring_service.py` to match.

**Add a language.** Progress messages: add an entry to `_STATUS_I18N` and `_ISO_TO_LANGUAGE` in `routers/search.py`. Card explanations: add to `_TEXT` and `_LANG_CODES` in `services/scoring_service.py`.

**Add a database change.** Create the next numbered file in `supabase/migrations/`, preview with `npx supabase db push --dry-run`, then push. Make migrations safe to re-run (`IF NOT EXISTS`) and backward compatible with the deployed server where you can.

**Change the stream format.** Update both `routers/search.py` and `frontend/lib/api.ts`, then refresh the shared fixture:

```bash
cd backend
UPDATE_SSE_FIXTURE=1 python -m pytest tests/mock/test_sse_contract.py
```

and run both test suites.

**Wipe the memories** (for example after changing scoring): sign in as an admin and call `POST /search/admin/clear-cache`.

**Read the logs.** Each log line starts with a tag:

| Tag | Meaning |
|---|---|
| `[SEARCH]` | Query, country, categories and shop counts chosen for this search |
| `[P1/TAVILY]` | Which shops were searched and how many pages came back |
| `[GATEKEEPER]` | URLs dropped or accepted by the product-page filter |
| `[FETCH-FAIL]`, `[GHOST]` | A page could not be downloaded (and why), and whether the web archive helped |
| `[CONTENDER]` | Pages dropped before scoring (out of stock, over budget, wrong category) |
| `[SCORING]` / `[P3/SCORING]` | How many products were scored, and the top scores |
| `[SANITY]` / `[P5/SANITY]` | Products removed by the final double-check |
| `[RESEARCH]`, `[EMBED]`, `[INTENT]`, `[OPENAI-ROUTER]` | AI calls, with the provider's error if any |
| `[RETAILERS]`, `[CACHE]`, `[DB-CACHE]` | Shop list and memory activity |

---

## Troubleshooting

| What you see | Likely cause | What to do |
|---|---|---|
| Website loads, but sign-in or search shows "Request failed: 500" | The server can't reach the database (project paused or deleted, wrong URL or keys) | Check the server log for `Name or service not known` or Supabase errors. Resume or recreate the project and fix `backend/.env`. |
| Server won't start: "validation errors for Settings" | A required variable is missing | Fill in every variable under *Required* in [Settings](#settings). |
| Browser console shows a CORS error | `FRONTEND_ORIGIN` or `NEXT_PUBLIC_API_URL` doesn't match the real addresses | Make them exact (scheme, host, port, no trailing slash). Rebuild the website after changing `NEXT_PUBLIC_API_URL`. |
| Passkey creation or sign-in fails | `RP_ID` / `FRONTEND_ORIGIN` don't match the site, or the page isn't HTTPS | Use `localhost` or HTTPS; set `RP_ID` to the bare domain. |
| "No pending registration challenge" or "Registration session expired" | The server restarted between the email and the passkey step, or you took too long | Start registration again. |
| The email link doesn't lead to the passkey page | Supabase **Site URL** is wrong, or the email templates were changed | Set the Site URL to the website and keep the default templates. |
| Log: `402 RESOURCE_EXHAUSTED` from Gemini | Google credit or quota used up | Add credit or use a different key. Meanwhile the search memory is off and community research is skipped; everything else works. |
| Log: `[FETCH-FAIL] 403_forbidden` then `proxy_non_200` | The shop blocks bots and the proxy is missing, out of credit, or also blocked | The shop is skipped. Check the proxy account, or accept that shop is unreadable. |
| Only 0 to 2 results | Pages were removed: out of stock, far over budget, not a product page, or the wrong product type | Try a higher budget or a broader description; check `[CONTENDER]` and `[SANITY]` in the log. |
| No local shops are used | Your profile country isn't recognised (use the English name, e.g. "Germany") or no shops are listed for it | Fix the country, or add shops for it. |
| Search memory never answers | Migration `012` not applied, Gemini embeddings failing, or the search was a refinement | Run `npx supabase db push`; check `[EMBED]` in the log. |
| Messages appear in English | The language wasn't detected, or isn't one of the 9 translated | Progress messages cover EN, RO, DE, FR, IT, ES, PL, NL, PT; card explanations cover EN and RO. |
| `POST /search/admin/clear-cache` returns 403 | Your email isn't in `ADMIN_EMAILS` | Add it (comma-separated) and restart the server. |
| `pytest` can't import modules | Run from the wrong folder | `cd backend` first. |

---

## Known Limitations

- **No automatic buying.** You buy on the shop's own website.
- **Some shops can't be read.** Shops that build pages in the browser (carturesti.ro), or block both direct visits and the proxy, return nothing.
- **Scoring depends on what a page shares.** Many shops publish no rating or delivery time, so those scores sit at "unknown" (40 to 50) and the ranking leans on price. Delivery estimates are approximate.
- **Currency conversion uses fixed approximate rates**, not live ones. It is only used to compare with your budget.
- **The Internet Archive rarely helps** for product pages.
- **The proxy costs money** and stops working if the account runs out of credit.
- **New shops were added from general knowledge.** The 33 Romanian shops in migration 011 haven't each been checked to be online and readable. Shops that block SmartShop are marked automatically after the first failed visit.
- **One server process only**, because sign-up state is kept in memory.
- **No rate limiting or bot protection.**
- **Three database tables lack proper access control** (see [Security and Privacy](#security-and-privacy)).
- **Needs a working database.** Registration, sign-in, history and two of the three memories live in Supabase.
- **Results vary.** Shop stock and prices change, and the AI steps aren't perfectly consistent.
- **Dead code remains:** `verify-otp`, `logistics_data.py`, `cloudflare-worker/`.

---

## Roadmap

Ideas, not promises.

- **Own machine-learning model.** Train a small model (image CNN plus title text) that checks whether a candidate is the right *type* of product, using the double-check's past verdicts as training data. It would replace most OpenAI calls and be measured on accuracy, cost per search and how often it has to fall back to the AI.
- **Fewer paid services.** Local embeddings instead of Gemini's; fewer or no proxy requests; evaluate fetching page content through Tavily instead of scraping.
- **Lock down the database.** Enable Row Level Security on `scrape_cache` and `hostile_domains`, and limit the `supported_retailers` policy to the service role. This is the most important item on the list.
- **Rate limiting** and abuse protection; sign-up state moved out of server memory so more than one server can run.
- **Clearer errors** when the database is unavailable ("service temporarily unavailable" instead of a generic failure).
- **Clean-up:** remove the unused `verify-otp` route, `logistics_data.py` and `cloudflare-worker/`; bring `CLAUDE.md` up to date.
- **More shops and languages** for card explanations.

### Potential improvement: a multimodal "find similar products" agent

**The idea.** Today you describe a product in words. With this feature you could also **upload a photo** (a chair you saw in a friend's flat, a screenshot of a jacket, your old broken kettle) and add a few hints, and SmartShop would find similar products on real shops and rank them by value as usual.

*Multimodal* means the model understands more than one kind of input at once, here **pictures and text together**.

**What the user would give**

| Input | Example |
|---|---|
| A photo or screenshot | A picture of a desk lamp |
| Budget | "under 150 RON" |
| Preferences in words | "same style but black", "smaller", "no plastic" |
| Optional extras | Preferred shops, country, new or refurbished |

**How it could work, step by step**

1. **Describe the picture.** A vision model turns the photo into facts: product type, colour, material, style and any visible brand or text. These facts feed the existing request-understanding step (①), so everything after it stays unchanged.
2. **Turn pictures into numbers.** An *image embedding* model (for example CLIP or SigLIP) converts the user's photo and the main photo of every candidate product into a list of numbers. Products that look alike get numbers that are close together.
3. **Mix in the user's words.** The same kind of model embeds the user's text ("but black"). Image and text numbers are combined into one query, so "like this photo, but black" is a single search.
4. **Find and compare.** Candidate product pages come from the normal search (④, ⑤). Each candidate's photo and title are compared with the query, and the closest ones are kept. A vector index (the project already uses Supabase, which supports `pgvector`) can store the product photos seen so far, so frequent searches don't repeat the work.
5. **Rank and explain.** The existing rule-based scorer (⑥) ranks the visually similar products on price, quality, delivery and seller trust. The card also shows a **"similarity"** hint, for example *"matches the shape and colour of your photo"*.
6. **Ask when unsure.** If the photo is ambiguous (several objects, or no clear product), the agent asks one question, like the chat does today.

**Why it is worth building**
- It helps when you don't know the product's name or brand, which words can't describe.
- It is a clear engineering problem rather than a spending problem. Open-source image and text models can run on a small server, so it fits the "at most about 10 dollars a month" goal.
- It reuses what exists: shop filtering, scraping, rule-based scoring and the chat flow.
- It gives the planned own-model work (above) a concrete job. A small model trained on product photos and titles could replace the double-check step and also power the similarity search.

**Open questions**
- **Speed.** Embedding every candidate photo adds time. Caching embeddings per product page is likely needed.
- **Quality of shop photos.** Many pages have several photos, banners or placeholders. Only the main product image should be used, and a missing one counts as "unknown".
- **Measuring it.** Build a small test set of photos with known good matches, and report how often the right product appears in the top 3, plus the cost and time per search.
- **Privacy.** Uploaded photos can contain people or private spaces. They should be processed for the search only, not stored, and this should be said plainly to the user.
- **Where it runs.** Small models can run on the server's CPU. Larger vision models are best called through an API and kept optional.

**Other ideas in the same direction**
- **Visual product-type check:** compare the product photo with the title, to catch accessories shown as the main item (a fridge filter listed as a fridge).
- **"Complete the look" or "compatible with" suggestions** (a case for this phone, a filter for this fridge).
- **Learning from clicks:** use which results people open as a gentle signal to adjust ranking, with the rule-based scores still as the base.
- **Price history:** store prices over time to show whether today's price is a real discount.

---

## Design Rules

1. **Card details are never stored.** SmartShop never asks for or keeps payment details. You pay on the shop's own website.
2. **Ranking is code, not AI.** The scores come from fixed, tested rules, so a confused AI or a shop page that tries to trick it can't change the order.
3. **Only real links.** A product is shown only if its page was actually found and read during the search.
4. **The shop list lives in the database.** Adding, removing or re-categorising a shop is a data change, not a code change.
5. **Always a fallback.** Each outside service (AI models, proxy, memories) can fail without breaking the search.
6. **Tests don't touch real services.** The fast suite fakes everything, so it is free and works offline.
7. **Missing information is "unknown", not "bad".** It scores 40, never 0.

---

## License

SmartShop is released under the **GNU General Public License v3.0**. See the `LICENSE` file.

---

## Glossary

| Term | Meaning |
|---|---|
| **API** | A way for programs to talk to each other. The server's API is what the website calls. |
| **API key** | A secret password that lets SmartShop use a paid service such as OpenAI or Gemini |
| **Backend / server** | The part of the app that runs on a computer somewhere and does the work |
| **Cache / memory** | A short-term store of results so they don't have to be fetched or calculated again |
| **CORS** | A browser safety rule: a website may only call servers that explicitly allow it |
| **Cosine similarity** | A number from 0 to 1 saying how close two meanings are; used to match similar searches |
| **Embedding** | A list of numbers capturing the *meaning* of a text, so similar texts get similar numbers |
| **Frontend** | The part of the app you see in your browser |
| **HTTPS** | The secure version of web addresses; required for passkeys outside `localhost` |
| **JSON-LD** | A tidy, hidden summary of a product (price, stock, rating) that shops put on pages for Google |
| **JWT / token** | A digital pass proving you are signed in; valid for 24 hours |
| **Migration** | A file that changes the database structure; applied in number order |
| **Passkey** | A login using your fingerprint, face or device PIN instead of a password |
| **pgvector** | A PostgreSQL add-on that lets the database compare meanings |
| **Proxy (residential)** | A middleman that sends a request through a normal home internet connection so the shop sees an ordinary visitor |
| **Row Level Security** | A database feature that blocks access to rows unless explicitly allowed |
| **Scraping** | Automatically downloading a web page and reading information from it |
| **Server-Sent Events (SSE)** | A way for the server to push live updates to the browser over one open connection |
| **Specialty (niche) shop** | A smaller shop focused on one kind of product, such as cycling gear or books |
| **Mainstream shop** | A big marketplace that sells a bit of everything, such as eMAG or Amazon |
| **Tier** | Whether a shop is specialty (`niche`) or big (`mainstream`) |
| **WebAuthn** | The web standard behind passkeys |
