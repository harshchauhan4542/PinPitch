// Cloudflare Worker: serves Pinpitch on a free https://<name>.workers.dev address by forwarding
// every request to Cloud Run. Paste into Cloudflare > Workers > your worker > Edit code > Deploy.
const ORIGIN = "https://pinpitch-419316499701.asia-southeast1.run.app";

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const headers = new Headers(request.headers);
    headers.set("X-Forwarded-For", request.headers.get("CF-Connecting-IP") || "");
    headers.set("X-Forwarded-Host", url.host);
    headers.set("X-Forwarded-Proto", "https");
    const init = { method: request.method, headers, redirect: "manual" };
    if (request.method !== "GET" && request.method !== "HEAD") init.body = request.body;
    return fetch(ORIGIN + url.pathname + url.search, init);
  },
};
