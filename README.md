# SmartShop AI: Your Personal Shopping Assistant

Tell SmartShop what you want to buy and your budget. It searches real online shops, reads the product pages and shows the three best options, ranked by value instead of by who paid for advertising.

> *"I need a fridge under 2000 RON"* · *"Sony noise-cancelling headphones, max 1500 lei"* · *"Find me something cheaper"*

A working prototype: a Next.js website and a Python (FastAPI) server. Coverage is best in Romania.

## What It Does

- **Chat-based search** in plain language, with a follow-up question if the budget or use case is missing.
- **Real products** read from real shop pages, in shops that sell that kind of product.
- **Top 3 picks** with price, value score, explanation and a link to the shop.
- **Refining:** "cheaper", "a different brand", or "Not satisfied?".
- **Photos** can be attached to describe what you mean.
- **Passkey login** (no passwords), search history and dark mode.

## What It Does Not Do

- **No buying or checkout.** You buy on the shop's own website.
- **No payments or card data.** It never asks for, processes or stores a card.
- **No fintech features.** No wallet, balance, top-ups or holding of user money.
- **No paid plans.** There is no billing or subscription.
- **No sponsored results.** Nothing in the code allows paid placement.

## Architecture

```
Browser: Next.js website
        │  HTTPS (JSON for login and history, a live stream for each search)
        ▼
FastAPI server
  routers/auth.py      registration, passkey login, tokens
  routers/search.py    search pipeline and history
  services/
    openai_router      OpenAI: understand the message, double-check picks
    gemini_service     Gemini: backup, community research, embeddings
    tavily_service     find product pages
    scraper_service    read shop pages: direct → proxy → web archive
    scoring_service    fixed ranking rules (no AI)
    retailers_service  choose shops by country, tier and category
    cache_service      6-hour search memory
        │
        ▼
Supabase (PostgreSQL + pgvector)
```

### How a search works

1. **① Understand** the request (product, budget, preferences, kind of shop).
2. **② Check the memory** for a similar search in the same country.
3. **③ Ask the community** what reviewers and forums recommend.
4. **④ Find product pages** with Tavily.
5. **⑤ Read the pages**: price, stock, rating, delivery.
6. **⑥ Score and rank**: cost 40%, quality 35%, delivery 15%, trust 10%.
7. **⑦ Double-check** that the picks are the right type of product.

With a `SERPAPI_API_KEY`, a **product catalog** is tried first: products come from Google Shopping, are saved in the database and reused for similar searches.

### Design rules

- Card details are never requested or stored.
- Ranking is code, not AI.
- Only links that were actually found are shown.
- Every database table has Row Level Security on with no policies; only the server can access data.
- The server keeps sign-up state in memory, so run **one instance**.

## Run It Locally

You need Python 3.12+, Node.js 20+ and a Supabase project.

```bash
npx supabase link --project-ref <your-project-ref>
npx supabase db push

cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload        # needs backend/.env, see below

cd ../frontend                   # in a new terminal
npm install
echo "NEXT_PUBLIC_API_URL=http://localhost:8000" > .env.local
npm run dev                      # http://localhost:3000
```

`backend/.env` requires `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ANON_KEY`, `GEMINI_API_KEY`, `TAVILY_API_KEY` and `JWT_SECRET`. Optional: `OPENAI_API_KEY` (recommended), `SERPAPI_API_KEY`, `PROXY_*`, `ADMIN_EMAILS`. A deployed site also needs `RP_ID` (the domain) and `FRONTEND_ORIGIN` (the full address). All settings are in `backend/core/config.py`.

Tests: `python -m pytest -m "not live" -q` in `backend/`, `npm test` in `frontend/`.

## Roadmap

Ideas, not promises.

- **Own machine-learning model.** Train a small model (image CNN plus title text) that checks whether a candidate is the right *type* of product, using the double-check's past verdicts as training data. It would replace most OpenAI calls and be measured on accuracy, cost per search and how often it has to fall back to the AI.
- **Fewer paid services.** Local embeddings instead of Gemini's; fewer or no proxy requests; evaluate fetching page content through Tavily instead of scraping.
- **Rate limiting** and abuse protection; sign-up state moved out of server memory so more than one server can run.
- **Clearer errors** when the database is unavailable ("service temporarily unavailable" instead of a generic failure).
- **Clean-up:** remove the unused `logistics_data.py` and `cloudflare-worker/`; bring `CLAUDE.md` up to date.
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

## License

GNU General Public License v3.0. See `LICENSE`.
