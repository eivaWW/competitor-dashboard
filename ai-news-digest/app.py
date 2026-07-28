import os, json, time, re
from datetime import datetime
from flask import Flask, jsonify, render_template_string, request
from anthropic import Anthropic
import feedparser
import requests
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
client = Anthropic()

# ── Sources ────────────────────────────────────────────────────────────────────
RSS_FEEDS = [
    ("TechCrunch AI",   "https://techcrunch.com/category/artificial-intelligence/feed/"),
    ("VentureBeat",     "https://venturebeat.com/category/ai/feed/"),
    ("MIT Tech Review", "https://www.technologyreview.com/feed/"),
    ("The Verge",       "https://www.theverge.com/ai-artificial-intelligence/rss/index.xml"),
    ("Wired",           "https://www.wired.com/feed/tag/artificial-intelligence/rss"),
    ("Ars Technica",    "https://feeds.arstechnica.com/arstechnica/technology-lab"),
    ("Google AI",       "https://blog.google/technology/ai/rss/"),
    ("OpenAI Blog",     "https://openai.com/blog/rss.xml"),
    ("HuggingFace",     "https://huggingface.co/blog/feed.xml"),
]

HN_AI_TERMS = {
    "ai", "llm", "gpt", "claude", "gemini", "openai", "anthropic",
    "machine learning", "neural", "chatgpt", "language model", "agi",
    "artificial intelligence", "mistral", "deepmind", "diffusion", "llama",
    "sora", "runway", "dall-e", "stable diffusion", "midjourney",
}

NEWS_API_KEY = os.getenv("NEWS_API_KEY", "")
CACHE_TTL = 30 * 60  # 30 minutes
_cache: dict = {}


# ── Fetchers ───────────────────────────────────────────────────────────────────
def fetch_rss() -> list[dict]:
    items = []
    for name, url in RSS_FEEDS:
        try:
            feed = feedparser.parse(url)
            for entry in feed.entries[:7]:
                title = (entry.get("title") or "").strip()
                if not title:
                    continue
                items.append({
                    "title": title,
                    "url": entry.get("link", ""),
                    "source": name,
                    "summary": re.sub(r"<[^>]+>", "", entry.get("summary", ""))[:350],
                    "published": entry.get("published", ""),
                    "raw_score": 0,
                })
        except Exception as ex:
            print(f"  RSS [{name}]: {ex}")
    return items


def fetch_hn() -> list[dict]:
    items = []
    try:
        ids = requests.get(
            "https://hacker-news.firebaseio.com/v0/topstories.json", timeout=8
        ).json()[:80]
        for sid in ids:
            try:
                s = requests.get(
                    f"https://hacker-news.firebaseio.com/v0/item/{sid}.json", timeout=4
                ).json() or {}
                t = (s.get("title") or "").lower()
                if any(k in t for k in HN_AI_TERMS) and s.get("url"):
                    items.append({
                        "title": s["title"],
                        "url": s["url"],
                        "source": "Hacker News",
                        "summary": "",
                        "published": datetime.fromtimestamp(s.get("time", 0)).strftime("%Y-%m-%d"),
                        "raw_score": s.get("score", 0),
                        "comments": s.get("descendants", 0),
                    })
                time.sleep(0.04)
            except Exception:
                pass
    except Exception as ex:
        print(f"  HN: {ex}")
    return items


def fetch_reddit() -> list[dict]:
    items = []
    headers = {"User-Agent": "ai-news-digest/1.0 (personal research tool)"}
    for sub in ["artificial", "MachineLearning", "singularity", "ChatGPT"]:
        try:
            data = requests.get(
                f"https://www.reddit.com/r/{sub}/hot.json?limit=15",
                headers=headers, timeout=8,
            ).json()
            for child in data["data"]["children"]:
                d = child["data"]
                if d.get("stickied"):
                    continue
                items.append({
                    "title": d["title"],
                    "url": d.get("url") or f"https://reddit.com{d['permalink']}",
                    "source": f"r/{sub}",
                    "summary": d.get("selftext", "")[:300],
                    "published": datetime.fromtimestamp(
                        d.get("created_utc", 0)
                    ).strftime("%Y-%m-%d"),
                    "raw_score": d.get("score", 0) // 8,  # normalize vs HN scale
                    "comments": d.get("num_comments", 0),
                })
            time.sleep(0.5)
        except Exception as ex:
            print(f"  Reddit r/{sub}: {ex}")
    return items


def fetch_newsapi() -> list[dict]:
    if not NEWS_API_KEY:
        return []
    try:
        data = requests.get(
            "https://newsapi.org/v2/everything",
            params={
                "q": "artificial intelligence OR OpenAI OR Anthropic OR LLM",
                "sortBy": "popularity",
                "pageSize": 20,
                "language": "en",
                "apiKey": NEWS_API_KEY,
            },
            timeout=10,
        ).json()
        return [
            {
                "title": a["title"],
                "url": a["url"],
                "source": a["source"]["name"],
                "summary": (a.get("description") or "")[:300],
                "published": (a.get("publishedAt") or "")[:10],
                "raw_score": 8,
            }
            for a in data.get("articles", [])
            if a.get("title") and a.get("url")
        ]
    except Exception as ex:
        print(f"  NewsAPI: {ex}")
        return []


# ── Processing ─────────────────────────────────────────────────────────────────
def normalize_title(t: str) -> str:
    return re.sub(r"\W+", "", t.lower())[:45]


def deduplicate(items: list[dict]) -> list[dict]:
    coverage: dict[str, int] = {}
    for item in items:
        k = normalize_title(item["title"])
        coverage[k] = coverage.get(k, 0) + 1

    seen: set[str] = set()
    out = []
    for item in items:
        k = normalize_title(item["title"])
        if k not in seen and item.get("title") and item.get("url"):
            seen.add(k)
            a = item.copy()
            a["coverage"] = coverage[k]
            # Cross-source coverage is a strong signal: +12 per additional source
            a["total_score"] = a["raw_score"] + (coverage[k] - 1) * 12
            out.append(a)
    return out


def claude_pick_marketing(articles: list[dict]) -> list[dict]:
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("  No ANTHROPIC_API_KEY — falling back to top-5 by score")
        top5 = sorted(articles, key=lambda x: x["total_score"], reverse=True)[:5]
        for a in top5:
            a["why"] = "Add ANTHROPIC_API_KEY to your .env file to get AI-curated marketing insights."
        return top5

    top40 = sorted(articles, key=lambda x: x["total_score"], reverse=True)[:40]
    numbered = "\n".join(
        f"{i+1}. [{a['source']}] {a['title']}"
        + (f"\n   {a['summary'][:200]}" if a["summary"] else "")
        for i, a in enumerate(top40)
    )

    response = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1200,
        messages=[
            {
                "role": "user",
                "content": (
                    "You're curating this week's top AI news for a marketing professional.\n\n"
                    "From these articles, pick the 5 most valuable for a marketer or CMO — "
                    "new AI products or features affecting businesses, shifts in how consumers "
                    "use AI, major industry moves, business adoption trends, or anything a "
                    "marketing team must know right now.\n\n"
                    f"Articles:\n{numbered}\n\n"
                    "Return ONLY valid JSON (no markdown, no extra text):\n"
                    '{"picks": [{"n": <number>, "why": "<2 crisp sentences>"}, ...]}'
                ),
            }
        ],
    )

    try:
        raw = response.content[0].text.strip().strip("`")
        if raw.lower().startswith("json"):
            raw = raw[4:].strip()
        data = json.loads(raw)
        result = []
        for p in data.get("picks", [])[:5]:
            idx = int(p["n"]) - 1
            if 0 <= idx < len(top40):
                a = top40[idx].copy()
                a["why"] = p.get("why", "")
                result.append(a)
        return result
    except Exception as ex:
        print(f"  Claude parse error: {ex}")
        print(f"  Raw: {response.content[0].text[:400]}")
        return []


def top_by_citations(articles: list[dict]) -> list[dict]:
    return sorted(articles, key=lambda x: x["total_score"], reverse=True)[:5]


# ── Cache & Refresh ────────────────────────────────────────────────────────────
def refresh_cache(force: bool = False) -> dict:
    global _cache
    now = time.time()
    if not force and _cache.get("ts") and now - _cache["ts"] < CACHE_TTL:
        return _cache

    print("\nFetching news sources...")
    raw: list[dict] = []
    raw += fetch_rss()
    raw += fetch_hn()
    raw += fetch_reddit()
    raw += fetch_newsapi()
    print(f"  Raw items: {len(raw)}")

    articles = deduplicate(raw)
    print(f"  Unique articles: {len(articles)}")

    print("  Asking Claude for marketing picks...")
    top_marketing = claude_pick_marketing(articles)
    top_cited = top_by_citations(articles)

    _cache = {
        "top_marketing": top_marketing,
        "top_cited": top_cited,
        "ts": now,
        "ts_str": datetime.now().strftime("%B %d, %Y · %H:%M"),
        "total_articles": len(articles),
    }
    print("  Done.\n")
    return _cache


# ── Routes ─────────────────────────────────────────────────────────────────────
@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/api/news")
def api_news():
    data = refresh_cache()
    return jsonify(data)


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    data = refresh_cache(force=True)
    return jsonify(data)


# ── HTML Dashboard ─────────────────────────────────────────────────────────────
HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>AI Weekly Digest</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #f0f2f5;
    color: #1a1a2e;
    min-height: 100vh;
  }

  header {
    background: linear-gradient(135deg, #0f0c29, #302b63, #24243e);
    color: white;
    padding: 1.75rem 2.5rem;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 1rem;
  }
  .header-left h1 {
    font-size: 1.6rem;
    font-weight: 700;
    letter-spacing: -0.03em;
  }
  .header-left p { font-size: 0.8rem; opacity: 0.6; margin-top: 0.3rem; }
  .header-right { display: flex; align-items: center; gap: 1rem; }
  .updated { font-size: 0.78rem; opacity: 0.6; }
  .refresh-btn {
    background: rgba(255,255,255,0.12);
    color: white;
    border: 1px solid rgba(255,255,255,0.25);
    padding: 0.45rem 1.1rem;
    border-radius: 6px;
    cursor: pointer;
    font-size: 0.82rem;
    font-weight: 500;
    transition: background 0.15s;
    letter-spacing: 0.01em;
  }
  .refresh-btn:hover { background: rgba(255,255,255,0.22); }
  .refresh-btn:disabled { opacity: 0.4; cursor: not-allowed; }

  main {
    max-width: 1180px;
    margin: 2rem auto;
    padding: 0 1.5rem;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 1.75rem;
    align-items: start;
  }
  @media (max-width: 820px) {
    main { grid-template-columns: 1fr; }
  }

  .section-header {
    display: flex;
    align-items: center;
    gap: 0.55rem;
    margin-bottom: 1rem;
    padding-bottom: 0.7rem;
    border-bottom: 2px solid transparent;
  }
  .section-header h2 { font-size: 1rem; font-weight: 700; }
  .section-count {
    margin-left: auto;
    font-size: 0.72rem;
    color: #9ca3af;
    font-weight: 400;
  }

  .col-marketing .section-header { border-color: #f59e0b; }
  .col-marketing .section-header h2 { color: #78350f; }
  .col-cited .section-header { border-color: #6366f1; }
  .col-cited .section-header h2 { color: #312e81; }

  .card {
    background: #fff;
    border-radius: 10px;
    padding: 1rem 1.15rem;
    margin-bottom: 0.75rem;
    box-shadow: 0 1px 3px rgba(0,0,0,0.07), 0 1px 2px rgba(0,0,0,0.05);
    display: flex;
    gap: 0.85rem;
    transition: box-shadow 0.15s, transform 0.15s;
  }
  .card:hover {
    box-shadow: 0 6px 16px rgba(0,0,0,0.1);
    transform: translateY(-1px);
  }

  .rank-badge {
    width: 27px;
    height: 27px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 700;
    font-size: 0.82rem;
    flex-shrink: 0;
    margin-top: 1px;
  }
  .col-marketing .rank-badge { background: #fef3c7; color: #92400e; }
  .col-cited .rank-badge { background: #ede9fe; color: #4c1d95; }

  .card-body { flex: 1; min-width: 0; }

  .card-meta {
    display: flex;
    align-items: center;
    gap: 0.45rem;
    margin-bottom: 0.35rem;
    flex-wrap: wrap;
  }
  .source-tag {
    font-size: 0.68rem;
    font-weight: 600;
    padding: 0.12rem 0.48rem;
    border-radius: 4px;
    background: #f3f4f6;
    color: #374151;
    white-space: nowrap;
  }
  .pub-date { font-size: 0.68rem; color: #9ca3af; }

  .card-title {
    font-size: 0.92rem;
    font-weight: 600;
    line-height: 1.45;
    color: #111827;
    margin-bottom: 0.45rem;
  }
  .card-title a { color: inherit; text-decoration: none; }
  .card-title a:hover { color: #6366f1; }

  .card-why {
    font-size: 0.8rem;
    color: #6b7280;
    line-height: 1.58;
    padding-left: 0.65rem;
    border-left: 2px solid #f59e0b;
    margin-top: 0.45rem;
  }
  .col-cited .card-why { border-color: #6366f1; }

  .card-metrics {
    display: flex;
    gap: 0.75rem;
    margin-top: 0.5rem;
    font-size: 0.72rem;
    color: #9ca3af;
  }
  .metric { display: flex; align-items: center; gap: 0.2rem; }

  /* Loading overlay */
  #loading {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(240,242,245,0.88);
    backdrop-filter: blur(4px);
    z-index: 200;
    align-items: center;
    justify-content: center;
    flex-direction: column;
    gap: 1.1rem;
  }
  #loading.show { display: flex; }
  .spinner {
    width: 38px; height: 38px;
    border: 3px solid #e5e7eb;
    border-top-color: #6366f1;
    border-radius: 50%;
    animation: spin 0.65s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  #loading-msg { color: #374151; font-size: 0.88rem; font-weight: 500; }
  #loading-sub { color: #9ca3af; font-size: 0.78rem; }

  .empty-state {
    text-align: center;
    padding: 2.5rem 1rem;
    color: #9ca3af;
    font-size: 0.85rem;
  }

  footer {
    text-align: center;
    padding: 1.75rem;
    font-size: 0.75rem;
    color: #c4c9d4;
  }
</style>
</head>
<body>

<div id="loading">
  <div class="spinner"></div>
  <div id="loading-msg">Fetching AI news…</div>
  <div id="loading-sub">Scanning RSS feeds, Hacker News &amp; Reddit</div>
</div>

<header>
  <div class="header-left">
    <h1>AI Weekly Digest</h1>
    <p id="header-sub">Your weekly briefing on what matters in AI</p>
  </div>
  <div class="header-right">
    <span class="updated" id="updated-label"></span>
    <button class="refresh-btn" id="refresh-btn" onclick="doRefresh()">↻ Refresh</button>
  </div>
</header>

<main>
  <div class="col-marketing">
    <div class="section-header">
      <span>🎯</span>
      <h2>Top 5 for Marketers</h2>
      <span class="section-count" id="mkt-count"></span>
    </div>
    <div id="marketing-cards"><div class="empty-state">Loading…</div></div>
  </div>

  <div class="col-cited">
    <div class="section-header">
      <span>🔥</span>
      <h2>Top 5 Most Cited</h2>
      <span class="section-count" id="cit-count"></span>
    </div>
    <div id="cited-cards"><div class="empty-state">Loading…</div></div>
  </div>
</main>

<footer id="footer"></footer>

<script>
function fmtDate(str) {
  if (!str) return '';
  try {
    const d = new Date(str);
    if (isNaN(d)) return str.slice(0, 10);
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  } catch { return str.slice(0, 10); }
}

function makeCard(a, rank) {
  const why = a.why
    ? `<div class="card-why">${a.why}</div>` : '';
  const metrics = (a.raw_score > 0 || a.coverage > 1 || a.comments > 0)
    ? `<div class="card-metrics">
        ${a.raw_score > 0 ? `<span class="metric">▲ ${a.raw_score}</span>` : ''}
        ${a.coverage > 1 ? `<span class="metric">◆ ${a.coverage} sources</span>` : ''}
        ${a.comments > 0 ? `<span class="metric">💬 ${a.comments}</span>` : ''}
       </div>` : '';
  return `
    <div class="card">
      <div class="rank-badge">${rank}</div>
      <div class="card-body">
        <div class="card-meta">
          <span class="source-tag">${a.source}</span>
          <span class="pub-date">${fmtDate(a.published)}</span>
        </div>
        <div class="card-title">
          <a href="${a.url}" target="_blank" rel="noopener noreferrer">${a.title}</a>
        </div>
        ${why}
        ${metrics}
      </div>
    </div>`;
}

function render(data) {
  const mkt = document.getElementById('marketing-cards');
  const cit = document.getElementById('cited-cards');

  if (data.top_marketing && data.top_marketing.length) {
    mkt.innerHTML = data.top_marketing.map((a, i) => makeCard(a, i + 1)).join('');
    document.getElementById('mkt-count').textContent = `${data.top_marketing.length} picks`;
  } else {
    mkt.innerHTML = '<div class="empty-state">No stories yet — hit Refresh to fetch.</div>';
  }

  if (data.top_cited && data.top_cited.length) {
    cit.innerHTML = data.top_cited.map((a, i) => makeCard(a, i + 1)).join('');
    document.getElementById('cit-count').textContent = `${data.top_cited.length} stories`;
  } else {
    cit.innerHTML = '<div class="empty-state">No stories yet — hit Refresh to fetch.</div>';
  }

  if (data.ts_str) {
    document.getElementById('updated-label').textContent = `Updated ${data.ts_str}`;
    document.getElementById('header-sub').textContent =
      `Your weekly AI briefing · ${data.total_articles || '—'} articles scanned`;
    document.getElementById('footer').textContent =
      `AI Weekly Digest · ${data.ts_str} · Sources: TechCrunch, VentureBeat, MIT, The Verge, Wired, Hacker News, Reddit`;
  }
}

async function doRefresh() {
  const btn = document.getElementById('refresh-btn');
  const overlay = document.getElementById('loading');
  const msg = document.getElementById('loading-msg');
  const sub = document.getElementById('loading-sub');

  btn.disabled = true;
  msg.textContent = 'Refreshing news…';
  sub.textContent = 'Fetching sources + asking Claude to curate — takes ~30s';
  overlay.classList.add('show');

  try {
    const res = await fetch('/api/refresh', { method: 'POST' });
    const data = await res.json();
    render(data);
  } catch (e) {
    alert('Error: ' + e.message);
  } finally {
    btn.disabled = false;
    overlay.classList.remove('show');
  }
}

// Initial load
(async () => {
  const overlay = document.getElementById('loading');
  const msg = document.getElementById('loading-msg');
  const sub = document.getElementById('loading-sub');

  msg.textContent = 'Fetching AI news…';
  sub.textContent = 'First load: scanning feeds + asking Claude (~30 seconds)';
  overlay.classList.add('show');

  try {
    const res = await fetch('/api/news');
    const data = await res.json();
    render(data);
  } catch (e) {
    document.getElementById('marketing-cards').innerHTML =
      '<div class="empty-state">Could not load. Is the server running?</div>';
  } finally {
    overlay.classList.remove('show');
  }
})();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    port = int(os.getenv("PORT", 5001))
    print(f"AI Weekly Digest — http://localhost:{port}")
    print("First load fetches all sources and asks Claude (~30 seconds).\n")
    app.run(debug=False, port=port)
