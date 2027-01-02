import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { getOrder, login, logout, readStoredSession } from '../../src/api/client';
import { catalogApi } from '../../src/features/catalog/catalogApi';
import PosSalePage from '../../src/features/pos/PosSalePage';
import { POS_NAVIGATION } from '../../src/layouts/pos/posNavigation';

const context = vi.hoisted(() => ({
  user: { id: 7, role: 'CASHIER' },
  branch: { id: 1, code: 'GM-001', name: 'GreenMart' },
}));
vi.mock('../../src/features/auth/useAuth', () => ({
  useAuth: () => ({ state: { status: 'authenticated', user: context.user } }),
}));
vi.mock('../../src/features/auth/useActiveBranch', () => ({
  useActiveBranch: () => ({ state: { status: 'active', branch: context.branch } }),
}));

const base = process.env.GREENMART_TEST_API_ORIGIN;
const password = process.env.GREENMART_DEMO_PASSWORD;
if (!base || !password || process.env.GREENMART_ALLOW_ISOLATED_WRITES !== '1') {
  throw new Error('Use an isolated demo stack and explicitly enable writes for this test.');
}
const origin = new URL(base);
if (origin.hostname !== '127.0.0.1' || origin.port === '8080' || !origin.port) {
  throw new Error('An isolated loopback API port is required.');
}
const realFetch = globalThis.fetch;
let lastOrderId: number | undefined;

afterEach(async () => {
  cleanup();
  if (readStoredSession()) await logout();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

it('creates and attaches a customer, sells to an existing customer and a walk-in, and reads receipts', async () => {
  vi.stubGlobal('fetch', async (path: string, init?: RequestInit) => {
    const url = new URL(path, origin);
    const response = await realFetch(url, init);
    if (url.pathname.endsWith('/orders/pos') && response.ok) {
      const order = (await response.clone().json()) as { id: number };
      lastOrderId = order.id;
    }
    return response;
  });
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const session = await login('thungan.gm001', password);
  context.user.id = session.user.id;
  context.branch = session.user.branches[0];
  const signal = new AbortController().signal;
  const customers = await catalogApi.customers({ page: 0, size: 5 }, signal);
  const existing = customers.content.find((customer) => customer.active);
  expect(existing).toBeTruthy();

  render(<PosSalePage item={POS_NAVIGATION[0]} />);
  const productSearch = screen.getByLabelText('Quét mã vạch hoặc tìm theo tên / SKU');
  async function addProduct() {
    const add = await screen.findAllByRole('button', { name: 'Thêm' }, { timeout: 15000 });
    fireEvent.click(add[0]);
    const checkout = screen.getByRole('button', { name: 'Thanh toán · F4' });
    await waitFor(() => expect((checkout as HTMLButtonElement).disabled).toBe(false), {
      timeout: 15000,
    });
    return checkout;
  }
  async function pay(customerId?: number) {
    fireEvent.click(await addProduct());
    fireEvent.click(screen.getByRole('button', { name: 'QR' }));
    fireEvent.click(screen.getByRole('button', { name: 'Hoàn tất' }));
    const receipt = await screen.findByRole(
      'dialog',
      { name: 'Thanh toán thành công' },
      { timeout: 15000 },
    );
    expect(lastOrderId).toBeDefined();
    const order = await getOrder(lastOrderId!, signal);
    expect(order.customer?.id).toBe(customerId);
    fireEvent.click(screen.getByRole('button', { name: 'Đơn hàng mới' }));
    return { receipt: receipt.textContent, order };
  }

  const phone = '091' + String(Math.floor(Math.random() * 10000000)).padStart(7, '0');
  fireEvent.change(screen.getByLabelText('Số điện thoại'), { target: { value: phone } });
  fireEvent.click(screen.getByRole('button', { name: 'Tìm khách' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Tạo nhanh khách' }, { timeout: 15000 }),
  );
  fireEvent.change(screen.getByRole('textbox', { name: 'Họ và tên' }), {
    target: { value: 'Khách kiểm thử SV04' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Tạo và gắn khách' }));
  expect(await screen.findByText(new RegExp(phone), {}, { timeout: 15000 })).toBeTruthy();
  const created = (await catalogApi.customers({ phone, page: 0, size: 1 }, signal)).content[0];
  const first = await pay(created.id);
  expect(first.order.customer?.phone).toBe(phone);
  expect(first.receipt).toContain(phone);

  fireEvent.change(screen.getByLabelText('Số điện thoại'), { target: { value: existing!.phone } });
  fireEvent.click(screen.getByRole('button', { name: 'Tìm khách' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Gắn khách' }, { timeout: 15000 }));
  const second = await pay(existing!.id);
  expect(second.order.customer?.name).toBe(existing!.name);
  expect(second.receipt).toContain(existing!.phone);

  expect(productSearch).toBeTruthy();
  const walkIn = await pay();
  expect(walkIn.order.customer == null).toBe(true);
}, 90000);
