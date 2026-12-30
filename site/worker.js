// Password gate in front of the job board, which the site shows at /.
//
// The job search (GitHub Actions) writes the finished jobs.html straight into this Worker's KV namespace. Visitors only
// get it with a session cookie, which they receive by entering BOARD_PASSWORD. Sessions are signed with SESSION_SECRET
// and the password itself, so changing the password signs everyone out.
//
// The Worker also starts the job search every 4 hours (see scheduled() below), because GitHub's own schedule often runs
// late or skips runs. When GitHub turns that start down, the board says so (startNotice()).
//
// And it takes in the job alert emails that are forwarded to jobs@ the site's domain (see email() below). The next search
// reads them.

const SESSION_COOKIE = "board_session";
const SESSION_DAYS = 30;
const SECURITY_HEADERS = {
  "X-Robots-Tag": "noindex, nofollow",
  "Referrer-Policy": "no-referrer",
  "X-Frame-Options": "DENY",
  "X-Content-Type-Options": "nosniff",
};
const BOARD_KEY = "jobs.html";
const TITLE = "Sudbury Job Board";
// The outcome of the latest start, so the board can say when the site couldn't start the search.
const START_KEY = "search_start.json";
// Who job alerts come from. jobboard/alerts.py reads mail from these only, so a change here needs the same change there.
const ALERT_SENDERS = ["donotreply@jobalert.indeed.com", "alert@indeed.com", "jobalerts-noreply@linkedin.com"];
const ALERTS_PREFIX = "mail/";
// Gmail only forwards mail to an address that confirms it wants it. The board shows what Gmail sent, to confirm with.
const GMAIL_SENDER = "forwarding-noreply@google.com";
const GMAIL_KEY = "gmail_request.json";
const LARGEST_EMAIL = 1024 * 1024;
// Who sent the latest email and what became of it, so the board can tell whether any arrive (latestEmail()).
const LATEST_KEY = "latest_email.json";
const DAY = 24 * 60 * 60; // seconds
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
    if (url.pathname !== "/") return redirect("/");

    if (!(await hasSession(request, env))) {
      return respond(loginPage(url.searchParams.has("failed") ? "That password didn't match." : ""), 200);
    }
    const [board, start, gmail, latest] = await Promise.all([BOARD_KEY, START_KEY, GMAIL_KEY, LATEST_KEY].map((key) => env.BOARD.get(key)));
    if (!board) return respond(messagePage("The board is warming up", "The first search hasn't finished yet. Check back in a few minutes."), 503);
    return respond(board.replace("<body>", () => "<body>" + startNotice(start) + gmailNotice(gmail))
      .replace("<!--latest email-->", () => latestEmail(latest)) // jobboard/page.py marks the place
      .replace("</body>", () => signOut() + "</body>"), 200);
  },

  async scheduled(controller, env, ctx) {
    ctx.waitUntil(startSearch(env));
  },

  // Mail to jobs@ the site's domain, once Cloudflare sends it here (see “Email alerts” in the README). Cloudflare has already
  // turned away mail with a forged sender. An error here makes the other mail server try again later.
  async email(message, env) {
    const from = /^[^<>]*<([^<>\s]+)>$|^([^<>\s,]+)$/.exec((message.headers.get("from") || "").trim());
    const sender = from ? (from[1] || from[2]).toLowerCase() : "";
    let what = "dropped unread: not from Indeed, LinkedIn or Gmail";
    if (message.rawSize > LARGEST_EMAIL) what = "dropped unread: too big";
    else if (sender === GMAIL_SENDER) {
      const raw = await new Response(message.raw).arrayBuffer();
      await env.BOARD.put(GMAIL_KEY, JSON.stringify(gmailRequest(raw, message)), { expirationTtl: 2 * DAY });
      what = "Gmail's request to confirm the forwarding";
    } else if (ALERT_SENDERS.includes(sender)) {
      const raw = await new Response(message.raw).arrayBuffer();
      // A search deletes each email it has read. The limit is for one that no search can read.
      await env.BOARD.put(`${ALERTS_PREFIX}${Date.now()}-${crypto.randomUUID()}`, raw, { expirationTtl: 7 * DAY });
      await env.BOARD.delete(GMAIL_KEY); // forwarding works, so there's nothing left to confirm
      what = "a job alert";
    }
    console.log(`email: ${what}`);
    try {
      await env.BOARD.put(LATEST_KEY, JSON.stringify({ at: new Date().toISOString(), from: sender, what }));
    } catch (e) {} // the storage turns down two writes in one second, and this one can be missed
  },
};

// Starts .github/workflows/jobs.yml through GitHub's API. Needs GH_DISPATCH_TOKEN, a fine-grained token for this
// repository with "Actions: Read and write" (see the README). Without it, GitHub's own fallback schedule runs it.
async function startSearch(env) {
  const token = secret(env, "GH_DISPATCH_TOKEN");
  const repo = env.GITHUB_REPO || "";
  if (!token || !/^[\w.-]+\/[\w.-]+$/.test(repo)) {
    console.log("job search: GH_DISPATCH_TOKEN or GITHUB_REPO isn't set, so GitHub's own schedule starts it instead");
    return;
  }
  let status = 0;
  let message = "";
  try {
    const response = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/jobs.yml/dispatches`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "job-board-worker",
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
  console.log(status === 204 ? "job search started" : `job search: GitHub answered ${status}: ${message}`);
  try {
    await env.BOARD.put(START_KEY, JSON.stringify({ at: new Date().toISOString(), status, message }));
  } catch (e) {
    console.log(`couldn't save the start's outcome: ${e}`);
  }
}

// A notice at the top of the board while the site can't start the search (nothing when it can).
function startNotice(saved) {
  let last = null;
  try { last = JSON.parse(saved || "null"); } catch (e) {}
  if (!last || last.status === 204) return "";
  const why = last.status === 401 ? "GitHub doesn't accept the token the site uses (GH_DISPATCH_TOKEN)"
    : last.status === 403 || last.status === 404 ? "the token the site uses (GH_DISPATCH_TOKEN) isn't allowed to start the search"
    : "GitHub didn't take the site's request";
  const said = last.message ? ` (GitHub said: “${escapeHtml(last.message)}”)` : "";
  return `<div class="wrap" style="padding-bottom:0"><div class="banner" role="status">The site couldn't start the last search: ${why}${said}. ` +
    `Searches still run on GitHub's backup schedule, which is often late. To fix it, follow “Keep the searches on time” in the README.</div></div>`;
}

// What Gmail's message says: who wants to forward mail here, and the code or link that allows it.
function gmailRequest(raw, message) {
  const subject = message.headers.get("subject") || "";
  let text = new TextDecoder().decode(raw);
  try { text = mailText(text); } catch (e) {} // then the board shows the message as it came
  const link = /https:\/\/mail(?:-settings)?\.google\.com\/mail\/vf-[\w%.~=&?+/-]+/.exec(text);
  const code = /\(#(\d{6,12})\)/.exec(subject) || /\bcode\b\D{0,20}(\d{6,12})\b/i.exec(text);
  const who = (`${text}\n${subject}`.match(/[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g) || []).find((address) => address.toLowerCase() !== message.to.toLowerCase());
  return { who: who || "", link: link ? link[0] : "", code: code ? code[1] : "", text: text.trim().slice(0, 2000) };
}

// The readable text of an email: its plain part, whichever of the usual ways it's encoded in.
function mailText(mail) {
  const parts = mail.replace(/\r\n/g, "\n").split(/^--.*$/m).map((part) => {
    const [head, ...body] = part.trimStart().split("\n\n");
    return { head, body: body.join("\n\n") };
  });
  const is = (part, kind) => new RegExp(`^content-type:\\s*text/${kind}`, "im").test(part.head);
  const { head, body } = parts.find((part) => is(part, "plain")) || parts.find((part) => is(part, "html")) || parts[0];
  const encoding = (/^content-transfer-encoding:\s*([\w-]+)/im.exec(head) || ["", ""])[1].toLowerCase();
  let bytes;
  if (encoding === "base64") bytes = atob(body.replace(/[^A-Za-z0-9+/]/g, ""));
  else if (encoding === "quoted-printable") bytes = body.replace(/=\n/g, "").replace(/=([0-9A-F]{2})/gi, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
  else return body;
  return new TextDecoder().decode(Uint8Array.from(bytes, (c) => c.charCodeAt(0)));
}

// A notice at the top of the board while Gmail waits for its forwarding to be confirmed (nothing when it doesn't).
function gmailNotice(saved) {
  let gmail = null;
  try { gmail = JSON.parse(saved || "null"); } catch (e) {}
  if (!gmail) return "";
  const how = [
    gmail.link ? `<a href="${escapeHtml(gmail.link)}" target="_blank" rel="noopener noreferrer">confirm it with Google</a>` : "",
    gmail.code ? `enter the code <b>${escapeHtml(gmail.code)}</b> in Gmail's forwarding settings` : "",
  ].filter(Boolean).join(", or ") || "follow Google's message below";
  return `<div class="wrap" style="padding-bottom:0"><div class="banner" role="status">Gmail asks whether <b>${escapeHtml(gmail.who || "someone")}</b> may forward mail to this board. ` +
    `If that's you, ${how}. If not, ignore this.<details><summary>Google's message</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">${escapeHtml(gmail.text)}</pre></details></div></div>`;
}

// A line in the list of where the jobs come from.
function latestEmail(saved) {
  let latest = null;
  try { latest = JSON.parse(saved || "null"); } catch (e) {}
  if (!latest) return "<li>Latest email: none has reached this board yet</li>";
  const at = new Date(latest.at).toLocaleString("en-CA", { timeZone: "America/Toronto", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  return `<li>Latest email: ${escapeHtml(at)}, from ${escapeHtml(latest.from || "an unreadable address")} (${escapeHtml(latest.what)})</li>`;
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function login(request, env) {
  const form = await request.formData();
  const password = String(form.get("password") || "");
  if (!secret(env, "BOARD_PASSWORD") || !(await sameSecret(password, secret(env, "BOARD_PASSWORD")))) {
    await new Promise((resolve) => setTimeout(resolve, 1000)); // slows down password guessing
    return redirect("/?failed=1");
  }
  const expires = String(Math.floor(Date.now() / 1000) + SESSION_DAYS * 86400);
  const cookie = `${SESSION_COOKIE}=${expires}.${await sign(env, expires)}; Path=/; Max-Age=${SESSION_DAYS * 86400}; HttpOnly; Secure; SameSite=Lax`;
  return redirect("/", cookie);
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

function loginPage(error) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>${TITLE}</title><style>${PAGE_STYLE}</style></head>
<body><main><h1>${TITLE}</h1><p>Enter the password to see the board.</p>
<form method="post" action="/login">
<input type="text" name="username" value="board" autocomplete="username" hidden>
<label for="password">Password</label>
<input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
${error ? `<p class="err" role="alert">${error}</p>` : ""}
<button type="submit">Show board</button>
</form></main></body></html>`;
}

function messagePage(title, text) {
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>${TITLE}</title><style>${PAGE_STYLE}</style></head>
<body><main><h1>${title}</h1><p>${text}</p></main></body></html>`;
}
