"use strict";

(() => {
    const app = document.querySelector("[data-reaction-flow]");
    if (!app) {
        return;
    }

    const startButton = document.getElementById("start-attempt");
    const leftButton = document.getElementById("left-response");
    const rightButton = document.getElementById("right-response");
    const stimulus = document.getElementById("stimulus");
    const waitingMessage = document.getElementById("waiting-message");
    const feedback = document.getElementById("practice-feedback");
    const progress = document.getElementById("practice-progress");

    let stimulusStartedAt = null;
    let responseLocked = true;
    let activeResponse = null;
    let pendingPayload = null;

    function getCookie(name) {
        const prefix = `${name}=`;
        for (const item of document.cookie.split(";")) {
            const cookie = item.trim();
            if (cookie.startsWith(prefix)) {
                return decodeURIComponent(cookie.slice(prefix.length));
            }
        }
        return "";
    }

    async function postJson(url, payload = null) {
        const options = {
            method: "POST",
            headers: {
                "X-CSRFToken": getCookie("csrftoken"),
            },
        };
        if (payload !== null) {
            options.headers["Content-Type"] = "application/json";
            options.body = JSON.stringify(payload);
        }

        const response = await fetch(url, options);
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(data.error || "No se pudo completar la operación.");
            error.status = response.status;
            throw error;
        }
        return data;
    }

    function setResponseEnabled(enabled) {
        leftButton.disabled = !enabled;
        rightButton.disabled = !enabled;
    }

    function showNetworkError(error, retryLabel) {
        feedback.className = "alert alert-danger mb-3";
        feedback.textContent = error.message || "Ocurrió un problema de conexión.";
        startButton.textContent = retryLabel;
        startButton.disabled = false;
    }

    async function beginAttempt() {
        if (pendingPayload !== null) {
            await submitResponse(pendingPayload);
            return;
        }
        stimulusStartedAt = null;
        activeResponse = null;
        responseLocked = true;
        startButton.disabled = true;
        setResponseEnabled(false);
        feedback.textContent = "";
        stimulus.textContent = "";
        waitingMessage.hidden = false;
        waitingMessage.textContent = "Preparando intento…";

        try {
            const data = await postJson(app.dataset.nextUrl);
            if (data.complete) {
                window.location.assign(data.redirect_url);
                return;
            }

            activeResponse = data.expected_response;
            responseLocked = true;
            waitingMessage.textContent = "Esperá…";

            window.setTimeout(() => {
                stimulus.textContent = activeResponse === "LEFT" ? "←" : "→";
                stimulus.setAttribute(
                    "aria-label",
                    activeResponse === "LEFT" ? "Izquierda" : "Derecha",
                );
                waitingMessage.hidden = true;
                stimulusStartedAt = performance.now();
                responseLocked = false;
                setResponseEnabled(true);
            }, data.wait_time_ms);
        } catch (error) {
            showNetworkError(error, "Reintentar");
        }
    }

    async function submitResponse(payload) {
        try {
            const data = await postJson(app.dataset.respondUrl, payload);
            pendingPayload = null;
            feedback.className = data.correct
                ? "alert alert-success mb-3"
                : "alert alert-warning mb-3";
            feedback.textContent = data.correct
                ? `Respuesta correcta. Tiempo: ${data.reaction_time_ms} ms.`
                : `Respuesta incorrecta. Tiempo: ${data.reaction_time_ms} ms.`;
            if (!data.is_valid) {
                feedback.textContent += " El tiempo quedó fuera del rango válido.";
            }
            progress.textContent = `Intentos completados: ${data.completed_attempts} de ${data.total_attempts}`;

            if (data.complete) {
                window.setTimeout(() => {
                    window.location.assign(data.redirect_url);
                }, 900);
                return;
            }

            startButton.textContent = "Siguiente intento";
            startButton.disabled = false;
        } catch (error) {
            if (error.status === 409) {
                feedback.className = "alert alert-warning mb-3";
                feedback.textContent = "El intento ya fue procesado. Recargando la fase…";
                window.setTimeout(() => window.location.reload(), 900);
                return;
            }
            showNetworkError(error, "Reintentar envío");
        }
    }

    function respond(participantResponse) {
        if (responseLocked || stimulusStartedAt === null) {
            return;
        }

        responseLocked = true;
        setResponseEnabled(false);
        const reactionTimeMs = Math.round(
            performance.now() - stimulusStartedAt,
        );
        pendingPayload = {
            participant_response: participantResponse,
            reaction_time_ms: reactionTimeMs,
        };
        submitResponse(pendingPayload);
    }

    startButton.addEventListener("click", beginAttempt);
    leftButton.addEventListener("click", () => respond("LEFT"));
    rightButton.addEventListener("click", () => respond("RIGHT"));
    document.addEventListener("keydown", (event) => {
        if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
            event.preventDefault();
            respond(event.key === "ArrowLeft" ? "LEFT" : "RIGHT");
        }
    });
})();
