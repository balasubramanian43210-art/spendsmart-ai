/**
 * SpendSmart AI — Frontend interactions & Chart.js dashboard rendering.
 */

const CATEGORY_COLORS = {
  Food: "#f97316",
  Travel: "#0284c7",
  Shopping: "#ec4899",
  Education: "#4f46e5",
  Entertainment: "#9333ea",
  Bills: "#eab308",
  Healthcare: "#ef4444",
  Other: "#64748b",
};

const FALLBACK_COLORS = [
  "#0d9488",
  "#4f46e5",
  "#f97316",
  "#ec4899",
  "#0284c7",
  "#9333ea",
  "#eab308",
  "#ef4444",
];

let categoryChartInstance = null;
let trendChartInstance = null;

function formatCurrency(value, currency = "$") {
  const amount = Number(value) || 0;
  return `${currency}${amount.toLocaleString(undefined, {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

/* ---------- Flash Alerts ---------- */
function initFlashAlerts() {
  document.querySelectorAll("[data-dismiss-flash]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const flash = btn.closest(".flash");
      if (flash) flash.remove();
    });
  });

  // Gently dismiss success/info banners after 5 seconds.
  document.querySelectorAll(".flash-success, .flash-info").forEach((flash) => {
    window.setTimeout(() => {
      flash.remove();
    }, 5000);
  });
}

/* ---------- Password Visibility Toggle ---------- */
function initPasswordToggles() {
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;

      const showing = input.type === "text";
      input.type = showing ? "password" : "text";
      btn.textContent = showing ? "Show" : "Hide";
    });
  });
}

/* ---------- Month Picker ---------- */
function initMonthPicker() {
  const monthInput = document.getElementById("month-select");
  const monthForm = document.getElementById("month-form");
  if (monthInput && monthForm) {
    monthInput.addEventListener("change", () => monthForm.submit());
  }
}

/* ---------- Add / Edit / Delete Modals ---------- */
function initTransactionModals() {
  const txModal = document.getElementById("tx-modal");
  const txForm = document.getElementById("tx-form");
  const txTitle = document.getElementById("tx-modal-title");
  const txSubmit = document.getElementById("tx-submit-btn");
  const typeExpense = document.getElementById("tx-type-expense");
  const typeIncome = document.getElementById("tx-type-income");
  const txAmount = document.getElementById("tx-amount");
  const txDate = document.getElementById("tx-date");
  const txCategory = document.getElementById("tx-category");
  const txDesc = document.getElementById("tx-description");

  const deleteModal = document.getElementById("delete-modal");
  const deleteForm = document.getElementById("delete-form");
  const deleteLabel = document.getElementById("delete-tx-label");

  if (!txModal || !txForm) return;

  const openModal = (modalEl) => {
    modalEl.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  };

  const closeModal = (modalEl) => {
    modalEl.classList.add("hidden");
    if (
      txModal.classList.contains("hidden") &&
      (!deleteModal || deleteModal.classList.contains("hidden"))
    ) {
      document.body.style.overflow = "";
    }
  };

  let isAddMode = true;

  const openAddModal = () => {
    isAddMode = true;
    txTitle.textContent = "Add Transaction";
    txSubmit.textContent = "Save Transaction";
    txForm.action = txForm.dataset.addAction;
    typeExpense.checked = true;
    typeIncome.checked = false;
    txAmount.value = "";
    txDate.value = txDate.dataset.defaultDate || "";
    txCategory.value = "Food";
    txDesc.value = "";
    openModal(txModal);
    window.setTimeout(() => txAmount.focus(), 50);
  };

  const openEditModal = (btn) => {
    isAddMode = false;
    const id = btn.dataset.id;
    const type = btn.dataset.type || "expense";
    txTitle.textContent = "Edit Transaction";
    txSubmit.textContent = "Update Transaction";
    txForm.action = txForm.dataset.editActionTemplate.replace("__ID__", id);
    typeExpense.checked = type === "expense";
    typeIncome.checked = type === "income";
    txAmount.value = btn.dataset.amount || "";
    txDate.value = btn.dataset.date || "";
    txCategory.value = btn.dataset.category || "Other";
    txDesc.value = btn.dataset.description || "";
    openModal(txModal);
    window.setTimeout(() => txAmount.focus(), 50);
  };

  // Suggest a sensible default category when switching type on a new entry.
  [typeExpense, typeIncome].forEach((radio) => {
    radio.addEventListener("change", () => {
      if (!isAddMode) return;
      if (typeIncome.checked) {
        txCategory.value = "Salary";
      } else {
        txCategory.value = "Food";
      }
    });
  });

  const addBtn = document.getElementById("open-add-modal");
  if (addBtn) addBtn.addEventListener("click", openAddModal);

  document.querySelectorAll("[data-open-add-shortcut]").forEach((btn) => {
    btn.addEventListener("click", openAddModal);
  });

  document.querySelectorAll("[data-edit-tx]").forEach((btn) => {
    btn.addEventListener("click", () => openEditModal(btn));
  });

  document.querySelectorAll("[data-close-modal]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(txModal));
  });

  txModal.addEventListener("click", (event) => {
    if (event.target === txModal) closeModal(txModal);
  });

  if (deleteModal && deleteForm && deleteLabel) {
    document.querySelectorAll("[data-delete-tx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.id;
        deleteLabel.textContent = btn.dataset.label || "this transaction";
        deleteForm.action = deleteForm.dataset.deleteActionTemplate.replace(
          "__ID__",
          id
        );
        openModal(deleteModal);
      });
    });

    document.querySelectorAll("[data-close-delete]").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(deleteModal));
    });

    deleteModal.addEventListener("click", (event) => {
      if (event.target === deleteModal) closeModal(deleteModal);
    });
  }

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (!txModal.classList.contains("hidden")) closeModal(txModal);
      if (deleteModal && !deleteModal.classList.contains("hidden")) {
        closeModal(deleteModal);
      }
    }
  });
}

/* ---------- Chart.js Rendering ---------- */
function renderCategoryChart(breakdown, currency) {
  const canvas = document.getElementById("categoryChart");
  const emptyState = document.getElementById("category-empty");
  const totalBadge = document.getElementById("doughnut-total");
  if (!canvas) return;

  if (totalBadge) {
    totalBadge.textContent = formatCurrency(breakdown.total, currency);
  }

  if (categoryChartInstance) {
    categoryChartInstance.destroy();
    categoryChartInstance = null;
  }

  if (!breakdown.labels.length || breakdown.total <= 0) {
    canvas.classList.add("hidden");
    if (emptyState) emptyState.classList.remove("hidden");
    return;
  }

  canvas.classList.remove("hidden");
  if (emptyState) emptyState.classList.add("hidden");

  const colors = breakdown.labels.map(
    (label, idx) =>
      CATEGORY_COLORS[label] || FALLBACK_COLORS[idx % FALLBACK_COLORS.length]
  );

  categoryChartInstance = new Chart(canvas, {
    type: "doughnut",
    data: {
      labels: breakdown.labels,
      datasets: [
        {
          data: breakdown.values,
          backgroundColor: colors,
          borderColor: "#ffffff",
          borderWidth: 2,
          hoverOffset: 8,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "66%",
      plugins: {
        legend: {
          position: "bottom",
          labels: {
            usePointStyle: true,
            pointStyle: "circle",
            padding: 14,
            font: { family: "Inter, sans-serif", size: 12, weight: "500" },
            color: "#334155",
          },
        },
        tooltip: {
          backgroundColor: "#0f172a",
          padding: 11,
          cornerRadius: 8,
          callbacks: {
            label(ctx) {
              const value = Number(ctx.raw) || 0;
              const pct =
                breakdown.total > 0
                  ? ((value / breakdown.total) * 100).toFixed(1)
                  : "0.0";
              return ` ${ctx.label}: ${formatCurrency(value, currency)} (${pct}%)`;
            },
          },
        },
      },
    },
  });
}

function renderTrendChart(trend, currency) {
  const canvas = document.getElementById("trendChart");
  if (!canvas) return;

  if (trendChartInstance) {
    trendChartInstance.destroy();
    trendChartInstance = null;
  }

  const ctx = canvas.getContext("2d");
  const gradient = ctx.createLinearGradient(0, 0, 0, 260);
  gradient.addColorStop(0, "rgba(13, 148, 136, 0.24)");
  gradient.addColorStop(1, "rgba(13, 148, 136, 0.0)");

  trendChartInstance = new Chart(canvas, {
    type: "line",
    data: {
      labels: trend.labels,
      datasets: [
        {
          label: "Expenses",
          data: trend.expenses,
          borderColor: "#0d9488",
          backgroundColor: gradient,
          borderWidth: 2.5,
          fill: true,
          tension: 0.35,
          pointRadius: 2,
          pointHoverRadius: 5,
          pointBackgroundColor: "#0d9488",
        },
        {
          label: "Income",
          data: trend.income,
          borderColor: "#10b981",
          backgroundColor: "transparent",
          borderWidth: 2,
          borderDash: [5, 5],
          fill: false,
          tension: 0.35,
          pointRadius: 0,
          pointHoverRadius: 4,
          pointBackgroundColor: "#10b981",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: {
        mode: "index",
        intersect: false,
      },
      plugins: {
        legend: {
          position: "bottom",
          labels: {
            usePointStyle: true,
            padding: 14,
            font: { family: "Inter, sans-serif", size: 12, weight: "500" },
            color: "#334155",
          },
        },
        tooltip: {
          backgroundColor: "#0f172a",
          padding: 11,
          cornerRadius: 8,
          callbacks: {
            label(ctx) {
              return ` ${ctx.dataset.label}: ${formatCurrency(ctx.raw, currency)}`;
            },
          },
        },
      },
      scales: {
        x: {
          grid: { display: false },
          ticks: {
            maxTicksLimit: 8,
            color: "#64748b",
            font: { family: "Inter, sans-serif", size: 11 },
          },
        },
        y: {
          beginAtZero: true,
          grid: { color: "#e2e8f0" },
          border: { display: false },
          ticks: {
            color: "#64748b",
            font: { family: "Inter, sans-serif", size: 11 },
            callback(value) {
              return `${currency}${value}`;
            },
          },
        },
      },
    },
  });
}

async function initCharts() {
  const root = document.getElementById("dashboard-root");
  if (!root || typeof Chart === "undefined") return;

  const chartsUrl = root.dataset.chartsUrl;
  const fallbackCurrency = root.dataset.currency || "$";
  if (!chartsUrl) return;

  try {
    const response = await fetch(chartsUrl, {
      headers: { Accept: "application/json" },
    });
    if (!response.ok) {
      throw new Error(`Failed to load charts (${response.status})`);
    }
    const payload = await response.json();
    const currency = payload.currency || fallbackCurrency;

    renderCategoryChart(payload.category_breakdown, currency);
    renderTrendChart(payload.daily_trend, currency);
  } catch (err) {
    console.error("Chart loading error:", err);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initFlashAlerts();
  initPasswordToggles();
  initMonthPicker();
  initTransactionModals();
  initCharts();
});
