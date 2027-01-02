import { beforeEach, describe, expect, it, vi } from 'vitest';
import {
  summarizeCustomerOrders,
  listCustomerOrders,
} from '../../../src/features/catalog/customerOrders';

const { request } = vi.hoisted(() => ({ request: vi.fn() }));
vi.mock('../../../src/api/client', () => ({ request }));

const customer = { id: 7, name: 'Mai', phone: '0912345678' };
const branch = { id: 1, code: 'GM-001', name: 'Quận 1' };
const order = (id: number, total: number) => ({
  id,
  code: `POS-${id}`,
  channel: 'POS',
  branch,
  customer,
  status: 'COMPLETED',
  total,
  createdAt: '2026-11-15T00:00:00Z',
});
const page = (index: number, content: ReturnType<typeof order>[], totalElements = 2) => ({
  page: index,
  size: 100,
  totalElements,
  totalPages: 2,
  content,
});

beforeEach(() => request.mockReset());

describe('customer order history', () => {
  it('uses the customer ID and the documented pagination parameters', async () => {
    const signal = new AbortController().signal;
    request.mockResolvedValue(page(0, [order(1, 120000)]));
    await listCustomerOrders(7, 0, 100, signal);
    expect(request).toHaveBeenCalledWith('/customers/{customerId}/orders', 'get', {
      path: { customerId: 7 },
      query: { page: 0, size: 100 },
      signal,
    });
  });

  it('sums all pages using the supplied accounting rule', async () => {
    request
      .mockResolvedValueOnce(page(0, [order(1, 120000)]))
      .mockResolvedValueOnce(page(1, [order(2, 80000)]));
    expect(
      await summarizeCustomerOrders(7, (item) => item.total, new AbortController().signal),
    ).toEqual({ count: 2, amount: 200000 });
  });

  it('rejects duplicate or foreign customer rows', async () => {
    request
      .mockResolvedValueOnce(page(0, [order(1, 120000)]))
      .mockResolvedValueOnce(page(1, [order(1, 120000)]));
    await expect(
      summarizeCustomerOrders(7, (item) => item.total, new AbortController().signal),
    ).rejects.toThrow('đã thay đổi');
    request.mockResolvedValueOnce(
      page(0, [{ ...order(2, 80000), customer: { ...customer, id: 8 } }]),
    );
    await expect(
      summarizeCustomerOrders(7, (item) => item.total, new AbortController().signal),
    ).rejects.toThrow('đã thay đổi');
  });

  it('does not return a partial total on changed pagination or request failure', async () => {
    request
      .mockResolvedValueOnce(page(0, [order(1, 120000)]))
      .mockResolvedValueOnce(page(1, [order(2, 80000)], 3));
    await expect(
      summarizeCustomerOrders(7, (item) => item.total, new AbortController().signal),
    ).rejects.toThrow('đã thay đổi');
    request.mockRejectedValueOnce(new Error('Forbidden'));
    await expect(
      summarizeCustomerOrders(7, (item) => item.total, new AbortController().signal),
    ).rejects.toThrow('Forbidden');
  });
});
