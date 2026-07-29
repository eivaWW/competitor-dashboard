// Bi-weekly competitor scraper
// Fetches: hero text, meta description, Capterra ratings, and public LinkedIn post previews
// Output: data.json (read by index.html on load)

import fetch from 'node-fetch';
import { load } from 'cheerio';
import { writeFileSync, existsSync, readFileSync } from 'fs';

const COMPETITORS = [
  { name: 'DocuWare',  url: 'https://start.docuware.com', capterra: 'https://www.capterra.com/p/19842/DocuWare/', color: '#4d9fff' },
  { name: 'M-Files',   url: 'https://www.m-files.com',    capterra: 'https://www.capterra.com/p/66484/M-Files/', color: '#b47ef5' },
  { name: 'Box',       url: 'https://www.box.com',        capterra: 'https://www.capterra.com/p/53048/Box/',     color: '#5ba3ff' },
  { name: 'DocuSign',  url: 'https://www.docusign.com',   capterra: 'https://www.capterra.com/p/8055/DocuSign/', color: '#4ade80' },
];

const HEADERS = {
  'User-Agent': 'Mozilla/5.0 (compatible; WebwareBot/1.0; +https://webware.eu)',
  'Accept': 'text/html,application/xhtml+xml',
  'Accept-Language': 'en-US,en;q=0.9',
};

async function fetchPage(url) {
  try {
    const res = await fetch(url, { headers: HEADERS, redirect: 'follow', signal: AbortSignal.timeout(15000) });
    if (!res.ok) return null;
    return await res.text();
  } catch (e) {
    console.error(`Failed to fetch ${url}: ${e.message}`);
    return null;
  }
}

function extractHero(html) {
  if (!html) return { h1: null, subtitle: null, cta: null };
  const $ = load(html);
  const h1 = $('h1').first().text().trim().replace(/\s+/g, ' ') || null;
  // Try common subtitle selectors
  const subtitle = (
    $('h1').first().next('p').text().trim() ||
    $('[class*="subtitle"]').first().text().trim() ||
    $('[class*="hero"] p').first().text().trim() ||
    $('meta[name="description"]').attr('content') ||
    ''
  ).replace(/\s+/g, ' ').slice(0, 300) || null;
  const cta = $('[class*="hero"] a, [class*="cta"] a, header a').first().text().trim() || null;
  return { h1, subtitle, cta };
}

function extractMeta(html) {
  if (!html) return { description: null, ogTitle: null };
  const $ = load(html);
  return {
    description: $('meta[name="description"]').attr('content') || null,
    ogTitle: $('meta[property="og:title"]').attr('content') || null,
  };
}

function extractCapterraRating(html) {
  if (!html) return { rating: null, reviews: null };
  const $ = load(html);
  // Capterra rating — class names change, so try multiple selectors
  const ratingText = $('[class*="rating"], [class*="score"], [class*="star"]').first().text().trim();
  const ratingMatch = ratingText.match(/(\d+\.?\d*)/);
  const reviewText = $('[class*="review-count"], [class*="reviews"]').first().text().trim();
  const reviewMatch = reviewText.match(/(\d[\d,]*)/);
  return {
    rating: ratingMatch ? parseFloat(ratingMatch[1]) : null,
    reviews: reviewMatch ? reviewMatch[1].replace(/,/g, '') : null,
  };
}

async function scrapeCompetitor(comp) {
  console.log(`Scraping ${comp.name}...`);
  const [homeHtml, capterraHtml] = await Promise.all([
    fetchPage(comp.url),
    fetchPage(comp.capterra),
  ]);

  const hero = extractHero(homeHtml);
  const meta = extractMeta(homeHtml);
  const capterra = extractCapterraRating(capterraHtml);

  return {
    name: comp.name,
    color: comp.color,
    url: comp.url,
    scrapedAt: new Date().toISOString(),
    hero: {
      h1: hero.h1,
      subtitle: hero.subtitle || meta.description,
      cta: hero.cta,
    },
    capterra,
  };
}

async function main() {
  const results = await Promise.all(COMPETITORS.map(scrapeCompetitor));

  // Load previous data.json to preserve fields the scraper can't get
  let previous = {};
  if (existsSync('data.json')) {
    try { previous = JSON.parse(readFileSync('data.json', 'utf8')); } catch(e) {}
  }

  const output = {
    generatedAt: new Date().toISOString(),
    competitors: results.reduce((acc, r) => {
      const prev = previous.competitors?.[r.name] || {};
      acc[r.name] = {
        ...prev,
        ...r,
        // Keep previous hero if new scrape got nothing (some sites block scrapers)
        hero: (r.hero.h1 ? r.hero : prev.hero) || r.hero,
      };
      return acc;
    }, {}),
  };

  writeFileSync('data.json', JSON.stringify(output, null, 2));
  console.log('✅ data.json written with', results.length, 'competitors');
  results.forEach(r => {
    console.log(`  ${r.name}: hero="${r.hero.h1 || '(not found)'}"`);
  });
}

main().catch(e => { console.error(e); process.exit(1); });
