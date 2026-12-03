// Password gate in front of the flight board, which the site shows at /.
//
// The flight search (GitHub Actions) writes the finished flights.html straight into this Worker's KV namespace. Visitors only get them with a session cookie, which they receive by entering BOARD_PASSWORD. Sessions
// are signed with SESSION_SECRET and the password itself, so changing the password signs everyone out.
//
// The Worker also starts the hourly flight search on the hour (see scheduled() below), because GitHub's own
// schedule often runs late or skips runs. When GitHub turns that start down, the board says so (startNotice()).

const SESSION_COOKIE = "board_session";
const SESSION_DAYS = 30;
const SECURITY_HEADERS = {
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "X-Content-Type-Options": "nosniff",
};
// Any other address, such as the old /flights, goes to /. (The SUV board, board.html, is no longer shown.)
const PAGES = {
  "/": { key: "flights.html", title: "Flight Board" },
};
// The outcome of the latest hourly start, so the board can say when the site couldn't start the search.
const START_KEY = "hourly_start.json";
const encoder = new TextEncoder();
// Secrets piped into `wrangler secret put` can pick up a trailing newline.
const secret = (env, name) => (env[name] || "").replace(/[\r\n]+$/, "");

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname.startsWith("www.")) {
      url.hostname = url.hostname.slice(4);
      return Response.redirect(url.toString(), 301);
    }
    if (url.pathname === "/robots.txt") return respond("User-agent: *\nDisallow: /\n", 200, "text/plain");
    if (url.pathname === "/login" && request.method === "POST") return login(request, env);
    if (url.pathname === "/logout") return redirect("/", `${SESSION_COOKIE}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax`);
    const path = url.pathname.replace(/\/+$/, "") || "/";
    const page = Object.hasOwn(PAGES, path) && PAGES[path];
    if (!page) return redirect("/");

    if (!(await hasSession(request, env))) {
      return respond(loginPage(url.searchParams.has("failed") ? "That password didn't match." : "", path), 200);
    }
    const [board, start] = await Promise.all([env.BOARD.get(page.key), env.BOARD.get(START_KEY)]);
    if (!board) return respond(messagePage(page.title, "The board is warming up", "The first search hasn't been uploaded yet. Check back in a few minutes."), 503);
    return respond(board.replace("<body>", "<body>" + startNotice(start)).replace("</body>", signOut() + "</body>"), 200);
  },

  async scheduled(controller, env, ctx) {
    ctx.waitUntil(startFlightSearch(env));
  },
};

// Starts .github/workflows/flights.yml through GitHub's API. Needs GH_DISPATCH_TOKEN, a fine-grained token for this
// repository with "Actions: Read and write" (see the README). Without it, GitHub's own fallback schedule runs it.
async function startFlightSearch(env) {
  const token = secret(env, "GH_DISPATCH_TOKEN");
  const repo = env.GITHUB_REPO || "";
  if (!token || !/^[\w.-]+\/[\w.-]+$/.test(repo)) {
    console.log("flight search: GH_DISPATCH_TOKEN or GITHUB_REPO isn't set, so GitHub's own schedule starts it instead");
    return;
  }
  let status = 0;
  let message = "";
  try {
    const response = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/flights.yml/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "price-board-worker",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: env.GITHUB_BRANCH || "main" }),
    });
    status = response.status;
    if (status !== 204) {
      const text = await response.text();
      try { message = String(JSON.parse(text).message || text); } catch (e) { message = text; }
    }
  } catch (e) {
    message = String(e);
  }
  message = message.slice(0, 200);
  console.log(status === 204 ? "flight search started" : `flight search: GitHub answered ${status}: ${message}`);
  try {
    await env.BOARD.put(START_KEY, JSON.stringify({ at: new Date().toISOString(), status, message }));
  } catch (e) {
    console.log(`couldn't save the hourly start's outcome: ${e}`);
  }
}

// A notice at the top of the board while the site's hourly start isn't working (nothing when it is).
function startNotice(saved) {
  let last = null;
  try { last = JSON.parse(saved || "null"); } catch (e) {}
  if (!last || last.status === 204) return "";
  const why = last.status === 401 ? "GitHub doesn't accept the token the site uses (GH_DISPATCH_TOKEN)"
    : last.status === 403 || last.status === 404 ? "the token the site uses (GH_DISPATCH_TOKEN) isn't allowed to start the search"
    : "GitHub didn't take the site's request";
  const said = last.message ? ` (GitHub said: “${escapeHtml(last.message)}”)` : "";
  return `<div class="wrap" style="padding-bottom:0"><div class="banner" role="status">The site couldn't start the hourly flight search: ${why}${said}. ` +
    `Searches still run on GitHub's backup schedule, which is often late. To fix it, follow “Make the flight search start on the hour” in the README.</div></div>`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function login(request, env) {
  const form = await request.formData();
  const password = String(form.get("password") || "");
  const next = Object.hasOwn(PAGES, String(form.get("next"))) ? String(form.get("next")) : "/"; // only ever one of our pages
  if (!secret(env, "BOARD_PASSWORD") || !(await sameSecret(password, secret(env, "BOARD_PASSWORD")))) {
    await new Promise((resolve) => setTimeout(resolve, 1000)); // slows down password guessing
    return redirect(`${next}?failed=1`);
  }
  const expires = String(Math.floor(Date.now() / 1000) + SESSION_DAYS * 86400);
  const cookie = `${SESSION_COOKIE}=${expires}.${await sign(env, expires)}; Path=/; Max-Age=${SESSION_DAYS * 86400}; HttpOnly; Secure; SameSite=Lax`;
  return redirect(next, cookie);
}

async function hasSession(request, env) {
  if (!secret(env, "BOARD_PASSWORD") || !secret(env, "SESSION_SECRET")) return false;
  const match = (request.headers.get("Cookie") || "").match(new RegExp(`(?:^|;\\s*)${SESSION_COOKIE}=([^;]+)`));
  if (!match) return false;
  const [expires, signature] = match[1].split(".");
  if (!expires || !signature || Number(expires) < Date.now() / 1000) return false;
  return sameSecret(signature, await sign(env, expires));
}

async function sign(env, payload) {
  const key = await crypto.subtle.importKey("raw", encoder.encode(`${secret(env, "SESSION_SECRET")}\n${secret(env, "BOARD_PASSWORD")}`),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, encoder.encode(payload)));
  return btoa(String.fromCharCode(...mac)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

// Compares digests rather than the raw strings, so the comparison takes the same time whatever the input.
async function sameSecret(a, b) {
  const [x, y] = await Promise.all([a, b].map((s) => crypto.subtle.digest("SHA-256", encoder.encode(s))));
  return crypto.subtle.timingSafeEqual(x, y);
}

function respond(body, status, type = "text/html; charset=utf-8") {
  return new Response(body, { status, headers: { "Content-Type": type, "Cache-Control": "no-store", ...SECURITY_HEADERS } });
}

function redirect(location, cookie) {
  const headers = { Location: location, "Cache-Control": "no-store", ...SECURITY_HEADERS };
  if (cookie) headers["Set-Cookie"] = cookie;
  return new Response(null, { status: 303, headers });
}

// A small "Sign out" link in the bottom corner of the board.
function signOut() {
  return `<nav aria-label="Account" style="position:fixed;right:12px;bottom:10px;z-index:10;font:12px system-ui,sans-serif;` +
    `background:rgba(128,128,128,.13);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);padding:3px 10px;border-radius:999px">` +
    `<a href="/logout" style="color:#858e9a;text-decoration:none">Sign out</a></nav>`;
}

const PAGE_STYLE = `
  :root { --bg: #f5f6f8; --panel: #fff; --ink: #111418; --muted: #5b6470; --line: #d0d5dd; --accent: #0a58ca; --err: #b3362c; color-scheme: light; }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #0f1115; --panel: #171a20; --ink: #e8eaee; --muted: #a3abb7; --line: #363b46; --accent: #7cb2ff; --err: #ff8b80; color-scheme: dark; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 16px; background: var(--bg); color: var(--ink);
         font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { width: 100%; max-width: 360px; background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 24px; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  p { margin: 0 0 16px; color: var(--muted); }
  label { display: block; font-weight: 600; margin-bottom: 6px; }
  input[type=password] { width: 100%; font: inherit; padding: 9px 10px; border: 1px solid var(--line); border-radius: 8px; background: var(--bg); color: var(--ink); }
  button { width: 100%; margin-top: 14px; font: inherit; font-weight: 600; padding: 10px; border: 0; border-radius: 8px; background: var(--accent); color: #fff; cursor: pointer; }
  .err { color: var(--err); margin: 10px 0 0; }`;

function loginPage(error, path) {
  const title = PAGES[path].title; // path is always one of PAGES, so it's safe to put in the page
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>${title}</title><style>${PAGE_STYLE}</style></head>
<body><main><h1>${title}</h1><p>Enter the password to see the board.</p>
<form method="post" action="/login">
<input type="text" name="username" value="board" autocomplete="username" hidden>
<input type="hidden" name="next" value="${path}">
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
${error ? `<p class="err" role="alert">${error}</p>` : ""}
<button type="submit">Show board</button>
</form></main></body></html>`;
}

function messagePage(pageTitle, title, text) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>${pageTitle}</title><style>${PAGE_STYLE}</style></head>
<body><main><h1>${title}</h1><p>${text}</p></main></body></html>`;
}
