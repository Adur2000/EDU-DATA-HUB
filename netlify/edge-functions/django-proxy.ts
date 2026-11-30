import type { Config, Context } from "@netlify/edge-functions";

// Reverse proxy: Netlify (public domain) -> Django origin (Railway).
//
// Django cannot run on Netlify, so every request is forwarded to the origin
// set in the DJANGO_ORIGIN_URL environment variable. The visitor's host,
// protocol and IP are passed along as X-Forwarded-* headers, which Django
// already honours (USE_X_FORWARDED_HOST, SECURE_PROXY_SSL_HEADER and
// CloudflareRealIPMiddleware), so links, redirects, cookies and CSRF checks
// all use the Netlify domain.

// Hop-by-hop headers must not be forwarded by a proxy (RFC 9110 §7.6.1).
const HOP_BY_HOP = [
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
];

const unavailable = (status: number) =>
  new Response(
    `<!doctype html><html lang="en"><head><meta charset="utf-8">` +
      `<meta name="viewport" content="width=device-width, initial-scale=1">` +
      `<meta name="robots" content="noindex"><title>EduDataHub</title></head>` +
      `<body style="font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0;background:#f5f7fb;color:#1c2333">` +
      `<main style="max-width:34rem;padding:2rem;text-align:center"><h1>EduDataHub</h1>` +
      `<p>The application is temporarily unavailable. Please try again in a few minutes.</p></main></body></html>`,
    {
      status,
      headers: {
        "content-type": "text/html; charset=utf-8",
        "cache-control": "no-store",
        "retry-after": "60",
      },
    },
  );

export default async (req: Request, context: Context) => {
  const originSetting = Netlify.env.get("DJANGO_ORIGIN_URL");
  if (!originSetting) {
    console.error("DJANGO_ORIGIN_URL is not set; cannot reach the Django app.");
    return unavailable(503);
  }

  let origin: URL;
  try {
    origin = new URL(originSetting);
  } catch {
    console.error("DJANGO_ORIGIN_URL is not a valid URL.");
    return unavailable(503);
  }

  const incoming = new URL(req.url);
  const target = new URL(incoming.pathname + incoming.search, origin);

  const headers = new Headers(req.headers);
  for (const name of HOP_BY_HOP) headers.delete(name);
  headers.delete("host");
  // Replace (never append to) client-supplied forwarding headers so a visitor
  // cannot spoof their IP or host.
  headers.set("x-forwarded-host", incoming.host);
  headers.set("x-forwarded-proto", incoming.protocol.replace(":", ""));
  if (context.ip) headers.set("x-forwarded-for", context.ip);
  headers.delete("cf-connecting-ip");
  // Ask for an uncompressed body: Netlify's CDN compresses the final response
  // for the visitor, and this avoids double-decoding by the edge runtime.
  headers.set("accept-encoding", "identity");

  // Buffer the request body so it is sent with a Content-Length header.
  // Django (WSGI) reads the body by CONTENT_LENGTH and would see an empty
  // body (lost form fields, CSRF failures) if it arrived chunked.
  const hasBody = req.method !== "GET" && req.method !== "HEAD";
  const body = hasBody ? await req.arrayBuffer() : undefined;

  let upstream: Response;
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body,
      // Pass Django's redirects straight to the browser.
      redirect: "manual",
    });
  } catch (error) {
    console.error(`Django origin unreachable: ${error}`);
    return unavailable(502);
  }

  const responseHeaders = new Headers(upstream.headers);
  for (const name of HOP_BY_HOP) responseHeaders.delete(name);
  responseHeaders.delete("content-encoding");
  responseHeaders.delete("content-length");

  // Keep visitors on the Netlify domain if the origin ever emits an absolute
  // redirect to its own hostname.
  const location = responseHeaders.get("location");
  if (location) {
    try {
      const loc = new URL(location, target);
      if (loc.host === origin.host) {
        loc.protocol = incoming.protocol;
        loc.host = incoming.host;
        responseHeaders.set("location", loc.toString());
      }
    } catch {
      // Leave unparsable Location headers untouched.
    }
  }

  return new Response(upstream.body, {
    status: upstream.status,
    statusText: upstream.statusText,
    headers: responseHeaders,
  });
};

export const config: Config = {
  path: "/*",
  excludedPath: ["/.netlify/*"],
};
