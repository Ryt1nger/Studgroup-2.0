"use strict";
(async () => {
  const app = window.Telegram?.WebApp;
  const status = document.getElementById("status");
  const puzzle = document.getElementById("puzzle");
  const button = document.getElementById("submit");
  const id = location.pathname.split("/").filter(Boolean).pop();
  if (!app?.initData || !/^[a-f0-9-]{36}$/.test(id)) {
    status.textContent = "Откройте кнопку «Пройти CAPTCHA» непосредственно из личного чата Telegram.";
    return;
  }
  app.ready();
  app.expand();
  const endpoint = "/api/manual/" + id;
  const call = async (action, extra = {}) => {
    const response = await fetch(endpoint + "/" + action, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      cache: "no-store",
      body: JSON.stringify({init_data: app.initData, ...extra}),
    });
    const data = await response.json();
    if (!response.ok) throw new Error("Сессия закрыта или недоступна. Откройте новую кнопку в боте.");
    return data;
  };
  const img = document.getElementById("challenge");
  const cancel = document.getElementById("cancel");
  let access, frame, start, busy = false;
  const update = async (action, extra = {}) => {
    if (busy) return;
    busy = true;
    button.disabled = cancel.disabled = true;
    status.textContent = "Ждём ответ страницы…";
    try {
      const result = await call(action, {access, frame, ...extra});
      if (result.screenshot) {
        access = result.access;
        frame = result.frame;
        img.src = result.screenshot;
        await img.decode();
        puzzle.hidden = false;
        status.textContent = "Выполните проверку на изображении";
      } else {
        img.removeAttribute("src");
        puzzle.hidden = true;
        status.textContent = result.status === "cancelled" ? "Задание отменено" :
          "Ответ передан. Результат проверки придёт в бот.";
      }
    } catch (error) {
      puzzle.hidden = true;
      img.removeAttribute("src");
      status.textContent = "Сессия недоступна. Проверьте последние сообщения бота.";
    } finally {
      button.disabled = cancel.disabled = busy = false;
    }
  };
  const point = e => {
    const b = img.getBoundingClientRect();
    return [(e.clientX - b.left) / b.width, (e.clientY - b.top) / b.height]
      .map(x => Math.min(1, Math.max(0, x)));
  };
  img.onpointerdown = e => {
    if (busy || !e.isPrimary) return;
    img.setPointerCapture(e.pointerId);
    start = point(e);
  };
  img.onpointercancel = () => { start = null; };
  img.onpointerup = e => {
    if (!start || !e.isPrimary) return;
    const drag = [...start, ...point(e)];
    start = null;
    update("move", {drag});
  };
  button.onclick = () => update("finish");
  cancel.onclick = () => update("cancel");
  await update("state");
})();
