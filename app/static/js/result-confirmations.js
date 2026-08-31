"use strict";

document.querySelectorAll("[data-confirm-download]").forEach((link) => {
    link.addEventListener("click", (event) => {
        if (!window.confirm(link.dataset.confirmMessage)) {
            event.preventDefault();
        }
    });
});

document.querySelectorAll("[data-confirm-submit]").forEach((form) => {
    form.addEventListener("submit", (event) => {
        if (!window.confirm(form.dataset.confirmMessage)) {
            event.preventDefault();
        }
    });
});
