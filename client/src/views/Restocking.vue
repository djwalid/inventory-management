<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.budgetControl') }}</h3>
        </div>
        <div class="budget-controls">
          <input
            v-model.number="budget"
            type="range"
            min="0"
            :max="maxBudget"
            :step="BUDGET_STEP"
            class="budget-slider"
            :aria-label="t('restocking.budget')"
          />
          <div class="budget-number">
            <span class="budget-prefix">{{ currencySymbol }}</span>
            <input
              :value="displayBudget"
              type="number"
              min="0"
              :step="currentCurrency === 'JPY' ? 1 : BUDGET_STEP"
              class="budget-input"
              :aria-label="t('restocking.budget')"
              @input="onBudgetInput"
            />
          </div>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ money(budget) }}</div>
        </div>
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.allocated') }}</div>
          <div class="stat-value">{{ money(allocated) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ money(remaining) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.maxLeadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { count: maxLeadTime }) }}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header actions-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ recommendations.length }})</h3>
          <button
            type="button"
            class="place-order-btn"
            :disabled="recommendations.length === 0 || submitting"
            @click="placeOrder"
          >
            {{ submitting ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="submitError" class="error submit-message">{{ submitError }}</div>
        <div v-if="placedOrder" class="success-message submit-message">
          {{ t('restocking.orderPlaced', { orderNumber: placedOrder.order_number }) }}
          <router-link to="/orders">{{ t('restocking.viewOrders') }}</router-link>
        </div>

        <div v-if="recommendations.length === 0" class="empty-state">
          {{ t('restocking.emptyState') }}
        </div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.quantity') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="rec in recommendations" :key="rec.sku">
                <td><strong>{{ rec.sku }}</strong></td>
                <td>{{ translateProductName(rec.name) }}</td>
                <td>
                  <span :class="['badge', rec.trend]">{{ t(`trends.${rec.trend}`) }}</span>
                </td>
                <td>{{ rec.quantity }} / {{ rec.target }}</td>
                <td>{{ money(rec.unit_cost, 2) }}</td>
                <td><strong>{{ money(rec.line_total, 2) }}</strong></td>
                <td>{{ t('restocking.days', { count: rec.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, onMounted } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals, convertAmount } from '../utils/currency'

// Slider granularity and rounding unit for the maximum budget (all in USD)
const BUDGET_STEP = 500
const BUDGET_MAX_ROUNDING = 1000

// Lower number = higher restocking priority
const TREND_PRIORITY = { increasing: 0, stable: 1, decreasing: 2 }

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const loading = ref(true)
    const error = ref(null)
    const forecasts = ref([])
    const budget = ref(0)

    const submitting = ref(false)
    const submitError = ref(null)
    const placedOrder = ref(null)

    const currencySymbol = computed(() => (currentCurrency.value === 'JPY' ? '¥' : '$'))

    // Budget is always held in USD (what the API expects); these helpers only format for display
    const money = (amount, decimals = 0) => {
      return decimals > 0
        ? formatCurrencyWithDecimals(amount, currentCurrency.value, decimals)
        : formatCurrency(amount, currentCurrency.value)
    }

    // Maximum budget = cost of fully restocking every item to its forecast, rounded up to the next 1,000
    const maxBudget = computed(() => {
      const total = forecasts.value.reduce(
        (sum, f) => sum + f.forecasted_demand * f.unit_cost,
        0
      )
      return Math.ceil(total / BUDGET_MAX_ROUNDING) * BUDGET_MAX_ROUNDING
    })

    // Growth % of forecast vs current demand; items with no current demand are treated as 0 growth
    const growth = (f) => (f.current_demand > 0 ? (f.forecasted_demand - f.current_demand) / f.current_demand : 0)

    // Items in restocking priority order: trend (increasing, stable, decreasing), then growth % descending
    const prioritized = computed(() => {
      return [...forecasts.value].sort((a, b) => {
        const byTrend = (TREND_PRIORITY[a.trend] ?? 3) - (TREND_PRIORITY[b.trend] ?? 3)
        if (byTrend !== 0) return byTrend
        return growth(b) - growth(a)
      })
    })

    // Greedy fill rule: walk items in priority order; each item gets
    // min(target, floor(remaining / unit_cost)) units. Items that get 0 are skipped,
    // and we keep going because a cheaper later item may still fit in what is left.
    // Money is tracked in integer cents so float error can never push the total over budget.
    const recommendations = computed(() => {
      let remainingCents = Math.round(budget.value * 100)
      const result = []

      for (const f of prioritized.value) {
        const unitCents = Math.round(f.unit_cost * 100)
        if (unitCents <= 0) continue

        const target = f.forecasted_demand
        const quantity = Math.min(target, Math.floor(remainingCents / unitCents))
        if (quantity <= 0) continue

        remainingCents -= quantity * unitCents
        result.push({
          sku: f.item_sku,
          name: f.item_name,
          trend: f.trend,
          target,
          quantity,
          unit_cost: f.unit_cost,
          line_total: (quantity * unitCents) / 100,
          lead_time_days: f.lead_time_days
        })
      }
      return result
    })

    const allocated = computed(() => {
      // Sum in cents to avoid accumulating float error
      const cents = recommendations.value.reduce((sum, r) => sum + Math.round(r.line_total * 100), 0)
      return cents / 100
    })

    const remaining = computed(() => Math.max(0, Math.round(budget.value * 100 - allocated.value * 100) / 100))

    const maxLeadTime = computed(() => {
      return recommendations.value.reduce((max, r) => Math.max(max, r.lead_time_days), 0)
    })

    // The number input shows the budget in the active display currency (USD or JPY)
    const displayBudget = computed(() => convertAmount(budget.value, currentCurrency.value))

    const onBudgetInput = (event) => {
      const raw = Number(event.target.value)
      if (!Number.isFinite(raw)) return
      // Convert back to USD, then clamp to the slider range
      const usd = currentCurrency.value === 'JPY' ? raw / 150 : raw
      budget.value = Math.min(maxBudget.value, Math.max(0, usd))
      // Re-sync the field in case the value was clamped
      event.target.value = displayBudget.value
    }

    const loadForecasts = async () => {
      try {
        loading.value = true
        error.value = null
        forecasts.value = await api.getDemandForecasts()
        // Default to 50% of max, rounded to the slider step
        budget.value = Math.round((maxBudget.value * 0.5) / BUDGET_STEP) * BUDGET_STEP
      } catch (err) {
        error.value = t('restocking.loadError') + ': ' + err.message
        console.error('Failed to load forecasts:', err)
      } finally {
        loading.value = false
      }
    }

    const placeOrder = async () => {
      if (recommendations.value.length === 0 || submitting.value) return
      submitting.value = true
      submitError.value = null
      placedOrder.value = null
      try {
        // Only SKU and quantity are sent; the server computes prices itself
        placedOrder.value = await api.createRestockOrder({
          budget: budget.value,
          items: recommendations.value.map(r => ({ sku: r.sku, quantity: r.quantity }))
        })
      } catch (err) {
        submitError.value = err.response?.data?.detail || err.message
      } finally {
        submitting.value = false
      }
    }

    onMounted(loadForecasts)

    return {
      t,
      BUDGET_STEP,
      currentCurrency,
      currencySymbol,
      translateProductName,
      loading,
      error,
      budget,
      maxBudget,
      displayBudget,
      onBudgetInput,
      recommendations,
      allocated,
      remaining,
      maxLeadTime,
      money,
      submitting,
      submitError,
      placedOrder,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-controls {
  display: flex;
  align-items: center;
  gap: 1.5rem;
  padding: 0 1.5rem 1.5rem;
}

.budget-slider {
  flex: 1;
  accent-color: #3b82f6;
}

.budget-number {
  display: flex;
  align-items: center;
  gap: 0.25rem;
  color: #64748b;
  font-weight: 600;
}

.budget-input {
  width: 9rem;
  padding: 0.5rem 0.75rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  color: #0f172a;
  font-size: 0.938rem;
}

.actions-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.place-order-btn {
  padding: 0.5rem 1.25rem;
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  font-weight: 600;
  cursor: pointer;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.submit-message {
  margin: 0 1.5rem 1rem;
}

.success-message {
  padding: 0.75rem 1rem;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  color: #166534;
  border-radius: 6px;
}

.success-message a {
  margin-left: 0.75rem;
  color: #2563eb;
  font-weight: 600;
}

.empty-state {
  padding: 2rem 1.5rem;
  text-align: center;
  color: #64748b;
}
</style>
