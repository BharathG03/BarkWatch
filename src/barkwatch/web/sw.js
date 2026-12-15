self.addEventListener("push", (event) => {
  const { title, message, url } = event.data.json();
  const hash = url ? new URL(url).hash : "";
  event.waitUntil(
    self.registration.showNotification(title, { body: message, icon: "icon-192.png", data: hash }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(`./${event.notification.data}`, self.registration.scope).href;
  event.waitUntil(
    (async () => {
      const [open] = await self.clients.matchAll({ type: "window" });
      if (!open) return self.clients.openWindow(target);
      await open.focus();
      open.postMessage({ hash: event.notification.data });
    })(),
  );
});
