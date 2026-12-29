// Web Push only. No fetch handler and no caches: private API responses must never be stored by the worker.
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (_) {}
  e.waitUntil(self.registration.showNotification(String(d.title || "Elestash"), { body: String(d.body || "You have a reminder"), icon: "/icon-192.png", tag: "elestash-reminder" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.matchAll({ type: "window" }).then((cs) => (cs[0] ? cs[0].focus() : self.clients.openWindow("/"))));
});
