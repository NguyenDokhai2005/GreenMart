import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, expect, it, vi } from 'vitest';
import { listOrders, login, logout, readStoredSession } from '../../src/api/client';
import { loadCustomerOrders } from '../../src/features/catalog/customerOrders';
import PosReceiptsPage from '../../src/features/pos/PosReceiptsPage';
import { money } from '../../src/features/pos/posMoney';
import { POS_NAVIGATION } from '../../src/layouts/pos/posNavigation';

const context = vi.hoisted(() => ({ branch: { id: 1, code: 'GM-001', name: 'GreenMart' } }));
vi.mock('../../src/features/auth/useActiveBranch', () => ({
  useActiveBranch: () => ({ state: { status: 'active', branch: context.branch } }),
}));

const base = process.env.GREENMART_TEST_API_ORIGIN;
const password = process.env.GREENMART_DEMO_PASSWORD;
if (!base || !password) throw new Error('Set the local demo API origin and password.');
const origin = new URL(base);
if (origin.hostname !== '127.0.0.1') throw new Error('Use a loopback demo API.');
const realFetch = globalThis.fetch;

afterEach(async () => {
  cleanup();
  if (readStoredSession()) await logout();
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

it('opens a real POS receipt, summarizes the linked customer, and opens the same receipt', async () => {
  vi.stubGlobal('fetch', (path: string, init?: RequestInit) =>
    realFetch(new URL(path, origin), init),
  );
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const session = await login('thungan.gm001', password);
  context.branch = session.user.branches[0];
  const signal = new AbortController().signal;
  const orders = await listOrders(
    { branchId: context.branch.id, channel: 'POS', page: 0, size: 100 },
    signal,
  );
  const order = orders.content.find((item) => item.status === 'COMPLETED' && item.customer);
  expect(order?.customer).toBeTruthy();
  const history = await loadCustomerOrders(order!.customer!.id, signal);
  const receipts = history.filter(
    (item) =>
      item.branch.id === context.branch.id &&
      item.channel === 'POS' &&
      (item.status === 'COMPLETED' || item.status === 'RETURNED'),
  );
  const total = receipts.reduce((sum, item) => sum + item.total, 0);
  render(
    <MemoryRouter initialEntries={[`/pos/receipts?orderId=${order!.id}`]}>
      <PosReceiptsPage item={POS_NAVIGATION[1]} />
    </MemoryRouter>,
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Xem tổng hợp hóa đơn' }, { timeout: 15000 }),
  );
  const totalLabel = await screen.findByText(
    'Tổng thanh toán trên hóa đơn',
    {},
    { timeout: 15000 },
  );
  expect(within(totalLabel.parentElement!).getByText(money(total))).toBeTruthy();
  expect(screen.getByText(order!.customer!.name)).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: order!.code }));
  expect(
    await screen.findByRole('article', { name: `Hóa đơn ${order!.code}` }, { timeout: 15000 }),
  ).toBeTruthy();
}, 60000);
