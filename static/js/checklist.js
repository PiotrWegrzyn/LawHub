// Ticks steps off without reloading the page. Without JavaScript the same
// buttons submit a normal form.
for (const form of document.querySelectorAll("form.tick")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const response = await fetch(form.action, {
      method: "POST",
      body: new FormData(form),
      headers: { Accept: "application/json" },
    });
    if (!response.ok) return form.submit();
    const { done, finished, total } = await response.json();
    form.closest(".step").classList.toggle("done", done);
    form.querySelector("button").setAttribute("aria-pressed", done);
    document.getElementById("finished").textContent = finished;
    const bar = document.querySelector(".progress");
    if (bar) {
      bar.setAttribute("aria-valuenow", finished);
      bar.firstElementChild.style.setProperty("--done", finished);
      bar.firstElementChild.style.setProperty("--total", total);
    }
  });
}
