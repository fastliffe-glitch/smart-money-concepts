const errorBanner = document.querySelector("#error-banner");
const orderForm = document.querySelector("#order-form");
const submitOrder = document.querySelector("#submit-order");
const symbolSelect = document.querySelector("#order-symbol");
const chartLine = document.querySelector("#chart-line");
const chartArea = document.querySelector("#chart-area");
const chartPoint = document.querySelector("#chart-point");
const chart = document.querySelector(".price-chart");

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });
  if (response.status === 401) {
    window.location.assign("/login");
    throw new Error("Session expirée.");
  }
  const result = response.headers.get("content-type")?.includes("application/json")
    ? await response.json()
    : null;
  if (!response.ok) {
    throw new Error(result?.detail || "La requête a échoué.");
  }
  return result;
}

function formatNumber(value, digits = 2) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "—";
  }
  return new Intl.NumberFormat("fr-FR", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number(value));
}

function formatMoney(value, currency) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) {
    return "—";
  }
  try {
    return new Intl.NumberFormat("fr-FR", {
      style: "currency",
      currency,
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }).format(Number(value));
  } catch {
    return `${formatNumber(value)} ${currency || ""}`.trim();
  }
}

function formatTime(timestamp) {
  if (!timestamp) {
    return "—";
  }
  return new Intl.DateTimeFormat("fr-FR", {
    day: "2-digit",
    month: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  }).format(new Date(timestamp * 1000));
}

function setTableMessage(body, columns, message) {
  const row = document.createElement("tr");
  const cell = document.createElement("td");
  cell.colSpan = columns;
  cell.className = "empty-row";
  cell.textContent = message;
  row.append(cell);
  body.replaceChildren(row);
}

function appendCells(body, values, classNames = []) {
  const row = document.createElement("tr");
  values.forEach((value, index) => {
    const cell = document.createElement("td");
    cell.textContent = String(value ?? "—");
    if (classNames[index]) {
      cell.className = classNames[index];
    }
    row.append(cell);
  });
  body.append(row);
}

function renderPositions(positions, currency) {
  const body = document.querySelector("#positions-body");
  body.replaceChildren();
  if (positions.length === 0) {
    setTableMessage(body, 7, "Aucune position ouverte sur le compte démo.");
    return;
  }
  positions.forEach((position) => {
    const pnlClass = Number(position.profit) >= 0 ? "positive" : "negative";
    appendCells(body, [
      position.symbol,
      position.side === "BUY" ? "Achat" : "Vente",
      formatNumber(position.volume, 2),
      formatNumber(position.open_price, 5),
      formatNumber(position.current_price, 5),
      `${formatNumber(position.stop_loss, 5)} / ${formatNumber(position.take_profit, 5)}`,
      formatMoney(position.profit, currency),
    ], ["", position.side === "BUY" ? "positive" : "negative", "", "", "", "", pnlClass]);
  });
}

function commandStatus(command) {
  if (command.status === "queued") {
    return "En attente du terminal";
  }
  if (command.status === "sent") {
    return Date.now() / 1000 - command.created_at > 45
      ? "Sans confirmation — vérifie MT5 avant toute nouvelle action"
      : "Envoyé à MT5";
  }
  if (command.status === "filled") {
    return "Exécuté en démo";
  }
  if (command.status === "failed") {
    return "Refusé par MT5";
  }
  if (command.status === "expired") {
    return "Expiré avant envoi";
  }
  if (command.status === "unconfirmed") {
    return "Vérifié manuellement — aucun renvoi";
  }
  return command.status;
}

function renderCommands(commands) {
  const body = document.querySelector("#commands-body");
  body.replaceChildren();
  if (commands.length === 0) {
    setTableMessage(body, 6, "Aucun ordre envoyé depuis cette interface.");
    return;
  }
  commands.forEach((command) => {
    const row = document.createElement("tr");
    const detail = command.ticket
      ? `#${command.ticket}${command.message ? ` · ${command.message}` : ""}`
      : command.message;
    const values = [
      formatTime(command.created_at),
      command.symbol,
      command.side === "BUY" ? "Achat" : "Vente",
      formatNumber(command.volume, 2),
      commandStatus(command),
    ];
    values.forEach((value, index) => {
      const cell = document.createElement("td");
      cell.textContent = String(value ?? "—");
      if (index === 2) {
        cell.className = command.side === "BUY" ? "positive" : "negative";
      } else if (index === 4) {
        cell.className = `command-${command.status}`;
      }
      row.append(cell);
    });
    const detailCell = document.createElement("td");
    detailCell.textContent = detail;
    if (command.status === "sent" && Date.now() / 1000 - command.created_at >= 60) {
      const resolveButton = document.createElement("button");
      resolveButton.type = "button";
      resolveButton.className = "resolve-command";
      resolveButton.dataset.commandId = command.id;
      resolveButton.textContent = "J’ai vérifié MT5";
      detailCell.append(document.createElement("br"), resolveButton);
    }
    row.append(detailCell);
    body.append(row);
  });
}

function renderDeals(deals, currency) {
  const body = document.querySelector("#deals-body");
  body.replaceChildren();
  if (deals.length === 0) {
    setTableMessage(body, 6, "Aucune opération clôturée reçue de MT5.");
    return;
  }
  deals.forEach((deal) => {
    appendCells(body, [
      formatTime(deal.timestamp),
      deal.symbol,
      deal.side === "BUY" ? "Achat" : "Vente",
      formatNumber(deal.volume, 2),
      formatMoney(deal.net_profit, currency),
      `#${deal.ticket}`,
    ], ["", "", deal.side === "BUY" ? "positive" : "negative", "", Number(deal.net_profit) >= 0 ? "positive" : "negative", ""]);
  });
}

function drawEquityChart(points) {
  chartLine.setAttribute("d", "");
  chartArea.setAttribute("d", "");
  chartPoint.setAttribute("opacity", "0");
  if (points.length === 0) {
    chart.setAttribute("aria-label", "Courbe d’équité en attente des données du compte démo");
    return;
  }

  const values = points.map((point) => point.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const padding = max === min ? Math.max(Math.abs(max) * 0.001, 1) : (max - min) * 0.12;
  const low = min - padding;
  const high = max + padding;
  const coordinates = points.map((point, index) => {
    const x = points.length === 1 ? 320 : 8 + (index / (points.length - 1)) * 624;
    const y = 195 - ((point.value - low) / (high - low)) * 160;
    return [x, y];
  });
  const linePath = coordinates
    .map(([x, y], index) => `${index === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");
  const [lastX, lastY] = coordinates[coordinates.length - 1];

  chartLine.setAttribute("d", linePath);
  chartArea.setAttribute("d", `${linePath} L${lastX.toFixed(1)} 210 L${coordinates[0][0].toFixed(1)} 210 Z`);
  chartPoint.setAttribute("cx", lastX.toFixed(1));
  chartPoint.setAttribute("cy", lastY.toFixed(1));
  chartPoint.setAttribute("opacity", "1");
  chart.setAttribute("aria-label", `Courbe d’équité du compte démo, ${points.length} relevés`);
  document.querySelector("#chart-start").textContent = formatTime(points[0].timestamp);
}

function renderSymbols(symbols) {
  const current = symbolSelect.value;
  symbolSelect.replaceChildren();
  symbols.forEach((symbol) => {
    const option = document.createElement("option");
    option.value = symbol;
    option.textContent = symbol;
    symbolSelect.append(option);
  });
  if (symbols.includes(current)) {
    symbolSelect.value = current;
  }
}

function renderDashboard(data) {
  const { terminal, account, performance } = data;
  const status = document.querySelector("#terminal-status");
  const notice = document.querySelector("#connection-notice");
  const connected = terminal.connected && terminal.demo;

  status.dataset.state = connected ? "online" : terminal.connected ? "blocked" : "offline";
  status.lastChild.textContent = connected
    ? " MT5 · démo connecté"
    : terminal.connected
      ? " MT5 · compte non démo bloqué"
      : " MT5 · hors ligne";

  if (connected) {
    notice.textContent = `Terminal connecté au serveur ${terminal.server}. Les ordres sont exécutés uniquement sur ce compte démo.`;
    notice.dataset.state = "online";
    document.querySelector("#account-subtitle").textContent =
      `Compte démo · serveur ${terminal.server} · dernière mise à jour ${formatTime(terminal.last_seen)}.`;
  } else {
    notice.textContent = terminal.connected
      ? "Compte non démo détecté : les ordres et les données de compte sont bloqués. L’EA doit tourner sur un compte démo."
      : "Le tableau de bord attend le pont MT5 sur ton PC Windows. Aucune valeur fictive n’est affichée.";
    notice.dataset.state = terminal.connected ? "blocked" : "offline";
    document.querySelector("#account-subtitle").textContent =
      "Connecte le pont MT5 pour afficher les données réelles du compte démo.";
  }

  const currency = terminal.currency;
  document.querySelector("#account-equity").textContent = formatMoney(account.equity, currency);
  document.querySelector("#account-balance").textContent = formatMoney(account.balance, currency);
  document.querySelector("#account-margin").textContent = formatMoney(account.free_margin, currency);
  document.querySelector("#position-count").textContent =
    connected ? String(account.position_count) : "—";

  const change = document.querySelector("#equity-change");
  change.textContent = performance.pnl === null
    ? "En attente du terminal MT5"
    : `${formatMoney(performance.pnl, currency)} depuis la connexion (${formatNumber(performance.pnl_percent, 2)} %)`;
  change.classList.toggle("positive", performance.pnl !== null && performance.pnl >= 0);
  change.classList.toggle("negative", performance.pnl !== null && performance.pnl < 0);

  drawEquityChart(performance.equity);
  document.querySelector("#chart-caption").textContent = performance.started_at
    ? `Courbe des derniers relevés · résultat net depuis le ${formatTime(performance.started_at)} · synchronisé par le pont MT5.`
    : "La courbe commencera à la première connexion du compte démo ; le résultat net reste calculé depuis cette connexion.";
  document.querySelector("#last-update").textContent = connected
    ? `DERNIÈRE SYNCHRONISATION · ${formatTime(terminal.last_seen)}`
    : "COMPTE MT5";
  document.querySelector("#positions-tag").textContent = connected ? "SYNCHRONISÉ" : "EN ATTENTE";
  submitOrder.disabled = !connected;
  submitOrder.textContent = connected ? "Envoyer l’ordre démo" : "Connecte MT5 pour envoyer";

  renderSymbols(data.allowed_symbols);
  renderPositions(data.positions, currency);
  renderCommands(data.commands);
  renderDeals(data.deals, currency);
}

async function refreshDashboard() {
  try {
    const data = await api("/api/dashboard");
    errorBanner.hidden = true;
    renderDashboard(data);
  } catch (error) {
    if (error.message !== "Session expirée.") {
      errorBanner.textContent = `Impossible d’actualiser le tableau de bord : ${error.message}`;
      errorBanner.hidden = false;
    }
  }
}

orderForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const formData = new FormData(orderForm);
  const order = {
    symbol: formData.get("symbol"),
    side: formData.get("side"),
    volume: Number(formData.get("volume")),
    sl_points: Number(formData.get("sl_points")),
    tp_points: Number(formData.get("tp_points")),
  };
  const confirmed = window.confirm(
    `Confirmer en compte MT5 DÉMO : ${order.side} ${order.volume.toFixed(2)} lot ${order.symbol}, ` +
    `SL ${order.sl_points} points, TP ${order.tp_points} points ?`,
  );
  if (!confirmed) {
    return;
  }

  submitOrder.disabled = true;
  submitOrder.textContent = "Envoi en cours…";
  errorBanner.hidden = true;
  try {
    await api("/api/orders", {
      method: "POST",
      body: JSON.stringify(order),
    });
    await refreshDashboard();
  } catch (error) {
    errorBanner.textContent = `Ordre non envoyé : ${error.message}`;
    errorBanner.hidden = false;
    await refreshDashboard();
  }
});

document.querySelector("#logout-button").addEventListener("click", async () => {
  try {
    await api("/api/logout", { method: "POST" });
  } finally {
    window.location.assign("/login");
  }
});

document.querySelector("#commands-body").addEventListener("click", async (event) => {
  const button = event.target.closest(".resolve-command");
  if (!button) {
    return;
  }
  const acknowledged = window.confirm(
    "Vérifie d’abord dans MT5 si l’ordre a été exécuté. Cette action ne renvoie ni n’annule aucun ordre ; elle libère seulement la file après ta vérification. Continuer ?",
  );
  if (!acknowledged) {
    return;
  }
  button.disabled = true;
  try {
    await api(`/api/orders/${encodeURIComponent(button.dataset.commandId)}/resolve`, {
      method: "POST",
      body: JSON.stringify({ acknowledged: true }),
    });
    await refreshDashboard();
  } catch (error) {
    errorBanner.textContent = `Impossible de résoudre l’ordre : ${error.message}`;
    errorBanner.hidden = false;
  }
});

document.querySelectorAll(".nav-link").forEach((link) => {
  link.addEventListener("click", () => {
    document.querySelector(".nav-link.active")?.classList.remove("active");
    link.classList.add("active");
  });
});

refreshDashboard();
window.setInterval(refreshDashboard, 10000);
