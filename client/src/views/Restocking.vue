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
        <div class="budget-header">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budget') }}</label>
          <span class="budget-value">{{ formatCurrency(budget, currentCurrency) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          type="range"
          class="budget-slider"
          min="0"
          :max="sliderMax"
          :step="sliderStep"
          :style="{ '--fill': fillPercent + '%' }"
        />
        <div class="budget-scale">
          <span>{{ formatCurrency(0, currentCurrency) }}</span>
          <span class="budget-hint">{{ t('restocking.budgetHint', { max: formatCurrency(maxBudget, currentCurrency) }) }}</span>
          <span>{{ formatCurrency(sliderMax, currentCurrency) }}</span>
        </div>
      </div>

      <div class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.recommendedCost') }}</div>
          <div class="stat-value">{{ formatCurrency(recommendation.total_cost, currentCurrency) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.remainingBudget') }}</div>
          <div class="stat-value">{{ formatCurrency(recommendation.remaining_budget, currentCurrency) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.itemsToRestock') }}</div>
          <div class="stat-value">{{ recommendation.items.length }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ orderLeadTime ? t('restocking.days', { count: orderLeadTime }) : '-' }}</div>
        </div>
      </div>

      <div v-if="placedOrder" class="order-confirmation">
        <span>{{ t('restocking.orderPlaced', { number: placedOrder.order_number, days: placedOrder.lead_time_days }) }}</span>
        <router-link to="/orders" class="confirmation-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="error">{{ submitError }}</div>

      <div class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.recommendations') }} ({{ recommendation.items.length }})</h3>
          <button
            class="place-order-btn"
            :disabled="!recommendation.items.length || placing || refreshing"
            @click="placeOrder"
          >
            {{ placing ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
        <div v-if="!recommendation.items.length" class="empty-state">
          {{ t('restocking.noRecommendations') }}
        </div>
        <div v-else class="table-container" :class="{ refreshing }">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.quantity') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
                <th class="num">{{ t('restocking.table.lineTotal') }}</th>
                <th class="num">{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in recommendation.items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ translateProductName(item.item_name) }}</td>
                <td><span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span></td>
                <td class="num">{{ item.shortfall.toLocaleString() }}</td>
                <td class="num">
                  <strong>{{ item.recommended_quantity.toLocaleString() }}</strong>
                  <span v-if="item.partial" class="badge warning partial-badge">{{ t('restocking.partial') }}</span>
                </td>
                <td class="num">{{ formatCurrencyWithDecimals(item.unit_cost, currentCurrency, 2) }}</td>
                <td class="num"><strong>{{ formatCurrencyWithDecimals(item.line_total, currentCurrency, 2) }}</strong></td>
                <td class="num">{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div v-if="recommendation.unfunded_items.length" class="card">
        <div class="card-header">
          <h3 class="card-title">{{ t('restocking.notFunded') }} ({{ recommendation.unfunded_items.length }})</h3>
        </div>
        <div class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th class="num">{{ t('restocking.table.shortfall') }}</th>
                <th class="num">{{ t('restocking.table.unitCost') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in recommendation.unfunded_items" :key="item.item_sku" class="unfunded-row">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ translateProductName(item.item_name) }}</td>
                <td><span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span></td>
                <td class="num">{{ item.shortfall.toLocaleString() }}</td>
                <td class="num">{{ formatCurrencyWithDecimals(item.unit_cost, currentCurrency, 2) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const SLIDER_STEP = 100

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency, translateProductName } = useI18n()

    const loading = ref(true)
    const refreshing = ref(false)
    const error = ref(null)
    const budget = ref(0)
    const maxBudget = ref(0)
    const recommendation = ref({ items: [], unfunded_items: [], total_cost: 0, remaining_budget: 0 })
    const placing = ref(false)
    const placedOrder = ref(null)
    const submitError = ref(null)

    // Round the slider's upper bound to a clean number just above the full-coverage budget.
    const sliderMax = computed(() => Math.max(1000, Math.ceil(maxBudget.value / 1000) * 1000))
    const fillPercent = computed(() => (sliderMax.value ? (budget.value / sliderMax.value) * 100 : 0))

    // The order arrives when its slowest item arrives.
    const orderLeadTime = computed(() =>
      recommendation.value.items.reduce((max, item) => Math.max(max, item.lead_time_days), 0)
    )

    // Responses can come back out of order while the slider is dragged; only the latest wins.
    let requestId = 0
    const fetchRecommendations = async (amount) => {
      const current = ++requestId
      const data = await api.getRestockRecommendations(amount)
      if (current === requestId) {
        recommendation.value = data
        maxBudget.value = data.max_budget
      }
      return data
    }

    let debounceTimer = null
    watch(budget, (amount) => {
      placedOrder.value = null
      submitError.value = null
      refreshing.value = true
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(async () => {
        try {
          await fetchRecommendations(amount)
        } catch (err) {
          error.value = 'Failed to load recommendations: ' + err.message
        } finally {
          refreshing.value = false
        }
      }, 200)
    })

    const placeOrder = async () => {
      placing.value = true
      submitError.value = null
      try {
        placedOrder.value = await api.createRestockOrder({
          budget: budget.value,
          items: recommendation.value.items.map(item => ({
            item_sku: item.item_sku,
            quantity: item.recommended_quantity
          }))
        })
      } catch (err) {
        submitError.value = 'Failed to place order: ' + (err.response?.data?.detail || err.message)
      } finally {
        placing.value = false
      }
    }

    onMounted(async () => {
      try {
        // A zero-budget call tells us what full coverage costs, which sizes the slider.
        const initial = await fetchRecommendations(0)
        const half = Math.round(initial.max_budget / 2 / SLIDER_STEP) * SLIDER_STEP
        budget.value = half
        await fetchRecommendations(half)
      } catch (err) {
        error.value = 'Failed to load recommendations: ' + err.message
      } finally {
        loading.value = false
        // Skip the debounced refetch triggered by setting the initial budget.
        clearTimeout(debounceTimer)
        refreshing.value = false
      }
    })

    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t,
      currentCurrency,
      translateProductName,
      formatCurrency,
      formatCurrencyWithDecimals,
      loading,
      refreshing,
      error,
      budget,
      maxBudget,
      sliderMax,
      sliderStep: SLIDER_STEP,
      fillPercent,
      recommendation,
      orderLeadTime,
      placing,
      placedOrder,
      submitError,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.5rem;
}

.budget-header {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 1rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
  text-transform: uppercase;
  letter-spacing: 0.05em;
}

.budget-value {
  font-size: 2rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  height: 8px;
  appearance: none;
  -webkit-appearance: none;
  border-radius: 4px;
  background: linear-gradient(to right, #3b82f6 0%, #3b82f6 var(--fill), #e2e8f0 var(--fill), #e2e8f0 100%);
  cursor: pointer;
  outline: none;
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: white;
  border: 3px solid #3b82f6;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
}

.budget-slider::-moz-range-thumb {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: white;
  border: 3px solid #3b82f6;
}

.budget-slider:focus-visible::-webkit-slider-thumb {
  box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.25);
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.75rem;
  font-size: 0.813rem;
  color: #64748b;
}

.budget-hint {
  color: #94a3b8;
}

.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 6px;
  padding: 0.625rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.order-confirmation {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 1rem;
  padding: 0.875rem 1.25rem;
  margin-bottom: 1.5rem;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  color: #166534;
  font-size: 0.875rem;
  font-weight: 500;
}

.confirmation-link {
  color: #166534;
  font-weight: 600;
  white-space: nowrap;
}

.empty-state {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}

.table-container {
  transition: opacity 0.15s;
}

.table-container.refreshing {
  opacity: 0.5;
}

.num {
  text-align: right;
}

.partial-badge {
  margin-left: 0.5rem;
}

.unfunded-row td {
  color: #64748b;
}

/* ---------- Responsive ---------- */
@media (max-width: 768px) {
  .budget-card {
    padding: 1rem;
  }

  .budget-header {
    flex-direction: column;
    gap: 0.25rem;
  }

  .budget-value {
    font-size: 1.75rem;
  }

  /* The full-coverage hint moves to its own line below the min/max labels. */
  .budget-scale {
    flex-wrap: wrap;
  }

  .budget-hint {
    order: 3;
    flex-basis: 100%;
    margin-top: 0.25rem;
  }

  .place-order-btn {
    width: 100%;
  }

  .order-confirmation {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
