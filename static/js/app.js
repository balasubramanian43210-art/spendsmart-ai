/**
 * SpendSmart AI — Frontend interactions, What-If Simulator & Chart.js rendering.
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
let whatIfChartInstance = null;

function formatCurrency(value, currency = "₹") {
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

/* ---------- Print Button ---------- */
function initPrintButton() {
  const btn = document.getElementById("print-report-btn");
  if (btn) {
    btn.addEventListener("click", () => window.print());
  }
}

/* ---------- Merchant Tabs ---------- */
function initMerchantTabs() {
  const buttons = document.querySelectorAll("[data-merchant-tab]");
  const bySpend = document.getElementById("merchants-by-spend");
  const byCount = document.getElementById("merchants-by-count");
  if (!buttons.length || !bySpend || !byCount) return;

  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const tab = btn.dataset.merchantTab;
      buttons.forEach((b) => b.classList.toggle("active", b === btn));
      bySpend.classList.toggle("hidden", tab !== "spend");
      byCount.classList.toggle("hidden", tab !== "count");
    });
  });
}

/* ---------- Generic Modal Helper ---------- */
function bindModal(openSelectors, closeSelectors, modalEl, onOpen) {
  if (!modalEl) return;
  const open = (trigger) => {
    if (onOpen) onOpen(trigger);
    modalEl.classList.remove("hidden");
    document.body.style.overflow = "hidden";
  };
  const close = () => {
    modalEl.classList.add("hidden");
    if (!document.querySelector(".modal-backdrop:not(.hidden)")) {
      document.body.style.overflow = "";
    }
  };

  openSelectors.forEach((sel) => {
    document.querySelectorAll(sel).forEach((btn) => {
      btn.addEventListener("click", () => open(btn));
    });
  });
  closeSelectors.forEach((sel) => {
    document.querySelectorAll(sel).forEach((btn) => {
      btn.addEventListener("click", close);
    });
  });
  modalEl.addEventListener("click", (event) => {
    if (event.target === modalEl) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !modalEl.classList.contains("hidden")) {
      close();
    }
  });
}

/* ---------- Add / Edit / Delete Transaction Modals ---------- */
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

  if (txModal && txForm) {
    let isAddMode = true;

    const openAdd = () => {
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
      window.setTimeout(() => txAmount.focus(), 50);
    };

    const openEdit = (btn) => {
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
      window.setTimeout(() => txAmount.focus(), 50);
    };

    [typeExpense, typeIncome].forEach((radio) => {
      radio.addEventListener("change", () => {
        if (!isAddMode) return;
        txCategory.value = typeIncome.checked ? "Salary" : "Food";
      });
    });

    bindModal(["#open-add-modal", "[data-open-add-shortcut]"], ["[data-close-modal]"], txModal, openAdd);
    bindModal(["[data-edit-tx]"], ["[data-close-modal]"], txModal, openEdit);
  }

  if (deleteModal && deleteForm && deleteLabel) {
    bindModal(["[data-delete-tx]"], ["[data-close-delete]"], deleteModal, (btn) => {
      deleteLabel.textContent = btn.dataset.label || "this transaction";
      deleteForm.action = deleteForm.dataset.deleteActionTemplate.replace("__ID__", btn.dataset.id);
    });
  }

  // Demo manager modal
  bindModal(["#open-demo-modal"], ["[data-close-demo]"], document.getElementById("demo-modal"));

  // Rule edit modal (/rules)
  const ruleModal = document.getElementById("rule-modal");
  const ruleForm = document.getElementById("rule-edit-form");
  if (ruleModal && ruleForm) {
    bindModal(["[data-edit-rule]"], ["[data-close-rule-modal]"], ruleModal, (btn) => {
      ruleForm.action = ruleForm.dataset.editTemplate.replace("__ID__", btn.dataset.id);
      document.getElementById("edit-rule-keyword").value = btn.dataset.keyword || "";
      document.getElementById("edit-rule-category").value = btn.dataset.category || "Other";
      document.getElementById("edit-rule-type").value = btn.dataset.type || "expense";
    });
  }

  // Goal edit modal (/goals)
  const goalModal = document.getElementById("goal-modal");
  const goalForm = document.getElementById("goal-edit-form");
  if (goalModal && goalForm) {
    bindModal(["[data-edit-goal]"], ["[data-close-goal-modal]"], goalModal, (btn) => {
      goalForm.action = goalForm.dataset.editTemplate.replace("__ID__", btn.dataset.id);
      document.getElementById("edit-goal-name").value = btn.dataset.name || "";
      document.getElementById("edit-goal-target").value = btn.dataset.target || "";
      document.getElementById("edit-goal-current").value = btn.dataset.current || "0";
      document.getElementById("edit-goal-date").value = btn.dataset.date || "";
    });
  }
}

/* ---------- Import Statement UI ---------- */
function initImportUI() {
  const fileInput = document.getElementById("statement-file");
  const fileLabel = document.getElementById("upload-file-label");
  if (fileInput && fileLabel) {
    fileInput.addEventListener("change", () => {
      if (fileInput.files && fileInput.files[0]) {
        const file = fileInput.files[0];
        const kb = (file.size / 1024).toFixed(1);
        fileLabel.textContent = `Selected: ${file.name} (${kb} KB)`;
      }
    });
  }

  const checkboxes = document.querySelectorAll(".import-check");
  const counterEl = document.getElementById("import-selected-count");
  const confirmBtn = document.getElementById("confirm-import-btn");
  if (!checkboxes.length) return;

  const updateCount = () => {
    let selected = 0;
    checkboxes.forEach((cb) => {
      if (cb.checked) selected += 1;
    });
    if (counterEl) {
      counterEl.textContent = `${selected} row(s) selected for import`;
    }
    if (confirmBtn) {
      confirmBtn.disabled = selected === 0;
    }
  };

  checkboxes.forEach((cb) => cb.addEventListener("change", updateCount));

  const selectNonDup = document.getElementById("select-non-dup");
  if (selectNonDup) {
    selectNonDup.addEventListener("click", () => {
      checkboxes.forEach((cb) => {
        cb.checked = cb.dataset.isDup !== "1";
      });
      updateCount();
    });
  }

  const selectNone = document.getElementById("select-none");
  if (selectNone) {
    selectNone.addEventListener("click", () => {
      checkboxes.forEach((cb) => {
        cb.checked = false;
      });
      updateCount();
    });
  }

  updateCount();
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
      interaction: { mode: "index", intersect: false },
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

/* ---------- What-If Simulator (Feature 6) ---------- */
function initWhatIfSimulator(whatIf, currency) {
  const slidersContainer = document.getElementById("whatif-sliders");
  const canvas = document.getElementById("whatIfChart");
  const savedMonthEl = document.getElementById("whatif-saved-month");
  const savedYearEl = document.getElementById("whatif-saved-year");
  const projScoreEl = document.getElementById("whatif-proj-score");
  const resetBtn = document.getElementById("whatif-reset-btn");

  if (!slidersContainer || !canvas || !whatIf) return;
  const categories = (whatIf.categories || []).slice(0, 6);

  if (!categories.length) {
    canvas.classList.add("hidden");
    return;
  }

  canvas.classList.remove("hidden");
  const cuts = {};
  categories.forEach((c) => {
    cuts[c.name] = 0;
  });

  // Render slider rows safely via DOM APIs (avoids innerHTML XSS).
  slidersContainer.textContent = "";
  const sliderRefs = [];

  categories.forEach((cat) => {
    const row = document.createElement("div");
    row.className = "whatif-row";

    const labelWrap = document.createElement("div");
    labelWrap.className = "whatif-row-head";
    const nameSpan = document.createElement("span");
    nameSpan.textContent = cat.name;
    const valSpan = document.createElement("strong");
    valSpan.textContent = `0% (${formatCurrency(0, currency)})`;
    labelWrap.appendChild(nameSpan);
    labelWrap.appendChild(valSpan);

    const slider = document.createElement("input");
    slider.type = "range";
    slider.min = "0";
    slider.max = "50";
    slider.step = "5";
    slider.value = "0";
    slider.className = "whatif-slider";
    slider.setAttribute("aria-label", `Cut ${cat.name} spending percentage`);

    slider.addEventListener("input", () => {
      cuts[cat.name] = Number(slider.value);
      updateSimulation();
    });

    row.appendChild(labelWrap);
    row.appendChild(slider);
    slidersContainer.appendChild(row);
    sliderRefs.push({ cat, slider, valSpan });
  });

  const baseExpense = Number(whatIf.expense) || 0;
  const baseIncome = Number(whatIf.income) || 0;
  const baseBudget = Number(whatIf.budget) || 0;
  const baseScore = Number(whatIf.base_health_score) || 0;

  if (whatIfChartInstance) {
    whatIfChartInstance.destroy();
  }

  whatIfChartInstance = new Chart(canvas, {
    type: "bar",
    data: {
      labels: categories.map((c) => c.name),
      datasets: [
        {
          label: "Current",
          data: categories.map((c) => c.amount),
          backgroundColor: "#cbd5e1",
          borderRadius: 6,
        },
        {
          label: "Simulated",
          data: categories.map((c) => c.amount),
          backgroundColor: "#0d9488",
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: "bottom",
          labels: {
            usePointStyle: true,
            padding: 10,
            font: { family: "Inter, sans-serif", size: 11 },
          },
        },
        tooltip: {
          backgroundColor: "#0f172a",
          padding: 10,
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
          ticks: { color: "#64748b", font: { size: 11 } },
        },
        y: {
          beginAtZero: true,
          grid: { color: "#e2e8f0" },
          border: { display: false },
          ticks: {
            color: "#64748b",
            font: { size: 10 },
            callback(value) {
              return `${currency}${value}`;
            },
          },
        },
      },
    },
  });

  function estimateProjectedScore(newExpense) {
    let delta = 0;
    if (baseIncome > 0) {
      const oldRate = ((baseIncome - baseExpense) / baseIncome) * 100;
      const newRate = ((baseIncome - newExpense) / baseIncome) * 100;
      delta += Math.max(0, (newRate - oldRate) * 0.7);
    } else if (baseExpense > 0) {
      delta += ((baseExpense - newExpense) / baseExpense) * 12;
    }
    if (baseBudget > 0 && baseExpense > baseBudget && newExpense <= baseBudget) {
      delta += 8;
    }
    return Math.min(100, Math.max(0, Math.round(baseScore + delta)));
  }

  function updateSimulation() {
    let monthlySaved = 0;
    const simulatedValues = [];

    sliderRefs.forEach(({ cat, valSpan }) => {
      const pct = cuts[cat.name] || 0;
      const saved = (cat.amount * pct) / 100;
      monthlySaved += saved;
      simulatedValues.push(Number((cat.amount - saved).toFixed(2)));
      valSpan.textContent = `${pct}% (-${formatCurrency(saved, currency)})`;
    });

    const newExpense = Math.max(0, baseExpense - monthlySaved);
    const projScore = estimateProjectedScore(newExpense);

    if (savedMonthEl) savedMonthEl.textContent = formatCurrency(monthlySaved, currency);
    if (savedYearEl) savedYearEl.textContent = formatCurrency(monthlySaved * 12, currency);
    if (projScoreEl) {
      const boost = projScore - baseScore;
      projScoreEl.textContent = boost > 0 ? `${projScore}/100 (+${boost})` : `${projScore}/100`;
      projScoreEl.classList.toggle("text-income", boost > 0);
    }

    whatIfChartInstance.data.datasets[1].data = simulatedValues;
    whatIfChartInstance.update();
  }

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      sliderRefs.forEach(({ cat, slider }) => {
        cuts[cat.name] = 0;
        slider.value = "0";
      });
      updateSimulation();
    });
  }
}

async function initCharts() {
  const root = document.getElementById("dashboard-root");
  if (!root || typeof Chart === "undefined") return;

  const chartsUrl = root.dataset.chartsUrl;
  const fallbackCurrency = root.dataset.currency || "₹";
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
    initWhatIfSimulator(payload.what_if, currency);
  } catch (err) {
    console.error("Chart loading error:", err);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initFlashAlerts();
  initPasswordToggles();
  initMonthPicker();
  initPrintButton();
  initMerchantTabs();
  initTransactionModals();
  initImportUI();
  initCharts();
});
