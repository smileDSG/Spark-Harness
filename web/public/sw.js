// Spark 笔记管家 —— 离线壳缓存。
//
// 原则：
//   1. 只有静态壳资源（index.html、带哈希的 js/css、图标、manifest）才进缓存
//   2. 导航请求（进页面）→ 网络优先，网络挂了才回落本地壳，保证能打开
//   3. **其余一律直连网络** —— 这个应用的 API 全是根路径（/agent、/automations、
//      /sessions…），没有 /api 前缀。旧版只排除 "/api"，导致所有同源 GET 被
//      缓存优先、第一次的响应被永久冻结（自动化列表第一次为空后就一直是空，
//      2026-10-06 排查定位）。所以改成白名单：静态资源才缓存，其余直接放行。
// 生产构建（npm run build）时才会注册，开发模式不启用，避免干扰热更新。

const CACHE = "spark-shell-v2"; // v2：收紧缓存范围，并清掉 v1 里被冻结的 API GET 响应
const SHELL = [
  "/",
  "/index.html",
  "/manifest.webmanifest",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
];

function isStaticAsset(url) {
  return (
    url.pathname.startsWith("/assets/") ||
    url.pathname === "/" ||
    url.pathname === "/index.html" ||
    url.pathname.startsWith("/icons/") ||
    url.pathname === "/manifest.webmanifest"
  );
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (
    event.request.method !== "GET" ||
    url.origin !== self.location.origin ||
    !isStaticAsset(url)
  ) {
    return; // API（根路径）与非静态资源：一律直连网络，不碰缓存
  }

  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request).catch(() => caches.match("/index.html")),
    );
    return;
  }

  event.respondWith(
    caches.match(event.request).then(
      (hit) =>
        hit ||
        fetch(event.request).then((resp) => {
          const copy = resp.clone();
          caches.open(CACHE).then((cache) => cache.put(event.request, copy));
          return resp;
        }),
    ),
  );
});
