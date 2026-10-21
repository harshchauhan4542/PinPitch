/* Website: nav, pricing toggle, scroll reveal. Works without JavaScript too. */
(() => {
  "use strict";
  document.documentElement.classList.add("js");

  const nav = document.querySelector(".nav");
  const onScroll = () => nav && nav.classList.toggle("scrolled", window.scrollY > 8);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  const toggle = document.querySelector(".nav-toggle");
  const links = document.getElementById("nav-links");
  if (toggle && links) {
    toggle.addEventListener("click", () => {
      const open = links.classList.toggle("open");
      toggle.setAttribute("aria-expanded", String(open));
    });
    links.addEventListener("click", (e) => {
      if (e.target.closest("a")) { links.classList.remove("open"); toggle.setAttribute("aria-expanded", "false"); }
    });
  }

  // Monthly / yearly pricing
  const opts = document.querySelectorAll(".toggle-opt");
  const setInterval_ = (interval) => {
    opts.forEach((o) => o.setAttribute("aria-pressed", String(o.dataset.interval === interval)));
    document.querySelectorAll("[data-monthly]").forEach((el) => { el.textContent = el.dataset[interval]; });
    document.querySelectorAll("[data-plan-link]").forEach((a) => {
      a.href = `${a.dataset.base}?plan=${a.dataset.planLink}&interval=${interval}`;
    });
  };
  opts.forEach((o) => o.addEventListener("click", () => setInterval_(o.dataset.interval)));

  // Reveal sections as they scroll into view
  const items = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) { en.target.classList.add("in"); io.unobserve(en.target); }
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.08 });
    items.forEach((el, i) => { el.style.transitionDelay = `${Math.min(i % 4, 3) * 70}ms`; io.observe(el); });
  } else {
    items.forEach((el) => el.classList.add("in"));
  }
})();
