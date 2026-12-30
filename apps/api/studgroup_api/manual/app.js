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
  const preview = document.getElementById("preview");
  const instructions = document.getElementById("instructions");
  let expiry;
  const clear = () => {
    clearTimeout(expiry);
    for (const image of document.images) image.removeAttribute("src");
    puzzle.hidden = true;
    access = null;
  };
  let access, frame, start, busy = false;
  window.addEventListener("pagehide", clear);
  for (const side of ["left","right"]) {
    const slider = document.getElementById("angle-" + side);
    const image = document.getElementById(side);
    const display = document.getElementById("value-" + side);
    const update = () => {
      const angle = Number(slider.value);
      image.style.transform = "rotate(" + angle + "deg)";
      display.textContent = angle + "°";
    };
    slider.addEventListener("input", update);
    update();
  }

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
        preview.hidden = !(result.left && result.right);
        instructions.hidden = !preview.hidden;
        if (!preview.hidden) {
          document.getElementById("left").src = result.left;
          document.getElementById("right").src = result.right;
          button.textContent = "Отправить решение";
        }
        clearTimeout(expiry);
        expiry = setTimeout(() => {
          clear();
          status.textContent = "Срок доступа истёк. Проверьте сообщения бота.";
        }, result.expires_in * 1000);
        puzzle.hidden = false;
        status.textContent = "Выполните проверку на изображении";
      } else {
        clear();
        status.textContent = result.status === "cancelled" ? "Задание отменено" :
          result.status === "changed" ? "Изображение изменилось. Дождитесь сообщения бота." :
          "Ответ передан. Результат проверки придёт в бот.";
      }
    } catch (error) {
      clear();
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
    if (busy || !preview.hidden || !e.isPrimary) return;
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
  button.onclick = () => {
    if (preview.hidden) return update("finish");
    const angle_left = Number(document.getElementById("angle-left").value);
    const angle_right = Number(document.getElementById("angle-right").value);
    if (!angle_left || !angle_right) {
      status.textContent = "Установите оба ползунка перед отправкой.";
      return;
    }
    update("answer", {angle_left, angle_right});
  };
  cancel.onclick = () => update("cancel");
  await update("state");
})();
