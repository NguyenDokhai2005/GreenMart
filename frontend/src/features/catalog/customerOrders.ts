import { request } from '../../api/client';
import type { components } from '../../api/schema';

type CustomerOrder = components['schemas']['OrderSummary'];
type CustomerOrderPage = components['schemas']['OrderSummaryPage'];

export function listCustomerOrders(
  customerId: number,
  page: number,
  size: number,
  signal: AbortSignal,
) {
  return request('/customers/{customerId}/orders', 'get', {
    path: { customerId },
    query: { page, size },
    signal,
  });
}

// The API has no aggregate endpoint or branch filter for customer orders.
export async function loadCustomerOrders(
  customerId: number,
  signal: AbortSignal,
): Promise<CustomerOrder[]> {
  const first: CustomerOrderPage = await listCustomerOrders(customerId, 0, 100, signal);
  const orders: CustomerOrder[] = [];
  const seen = new Set<number>();
  function addPage(page: CustomerOrderPage, expectedPage: number) {
    if (
      page.page !== expectedPage ||
      page.totalElements !== first.totalElements ||
      page.totalPages !== first.totalPages
    ) {
      throw new Error('Lịch sử hóa đơn đã thay đổi. Vui lòng tải lại.');
    }
    for (const order of page.content) {
      if (seen.has(order.id) || (order.customer && order.customer.id !== customerId)) {
        throw new Error('Lịch sử hóa đơn đã thay đổi. Vui lòng tải lại.');
      }
      seen.add(order.id);
      orders.push(order);
    }
  }
  addPage(first, 0);
  for (let page = 1; page < first.totalPages; page++) {
    if (signal.aborted) throw new DOMException('Aborted', 'AbortError');
    addPage(await listCustomerOrders(customerId, page, 100, signal), page);
  }
  if (seen.size !== first.totalElements) {
    throw new Error('Lịch sử hóa đơn đã thay đổi. Vui lòng tải lại.');
  }
  return orders;
}

// The caller supplies the accounting rule.
export async function summarizeCustomerOrders(
  customerId: number,
  amountForOrder: (order: CustomerOrder) => number,
  signal: AbortSignal,
): Promise<{ count: number; amount: number }> {
  const orders = await loadCustomerOrders(customerId, signal);
  let amount = 0;
  for (const order of orders) {
    const value = amountForOrder(order);
    if (!Number.isSafeInteger(value) || !Number.isSafeInteger(amount + value)) {
      throw new Error('Tổng tiền hóa đơn không hợp lệ.');
    }
    amount += value;
  }
  return { count: orders.length, amount };
}
