import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import PosReceiptsPage from '../../../src/features/pos/PosReceiptsPage';
import { POS_NAVIGATION } from '../../../src/layouts/pos/posNavigation';

const { listOrders, getOrder, request } = vi.hoisted(() => ({
  listOrders: vi.fn(),
  getOrder: vi.fn(),
  request: vi.fn(),
}));
vi.mock('../../../src/api/client', () => ({ listOrders, getOrder, request }));
vi.mock('../../../src/features/auth/useActiveBranch', () => ({
  useActiveBranch: () => ({
    state: { status: 'active', branch: { id: 1, code: 'GM-001', name: 'Quận 1' } },
  }),
}));

const order = {
  id: 42,
  code: 'POS-GM001-20261116-0042',
  branch: { id: 1, code: 'GM-001', name: 'Quận 1' },
  channel: 'POS',
  status: 'COMPLETED',
  createdAt: '2026-11-16T09:00:00+07:00',
  total: 108000,
  createdBy: { id: 5, fullName: 'Trần Thu Ngân' },
  customer: { id: 7, name: 'Lê Hoàng Mai', phone: '0900000000' },
  items: [
    {
      id: 9,
      productId: 11,
      sku: 'SUA-TH',
      name: 'Sữa tươi',
      unit: 'hộp',
      quantity: 2,
      unitPrice: 64000,
      discount: 12000,
      lineTotal: 116000,
      promotion: { id: 3, code: 'KM-SUA', discount: 12000 },
    },
  ],
  subtotal: 128000,
  itemDiscount: 12000,
  orderDiscount: 8000,
  manualDiscount: 0,
  discount: 20000,
  orderPromotion: { id: 4, code: 'DON-8K', discount: 8000 },
  payments: [
    { id: 8, method: 'CASH', status: 'PAID', amount: 108000, cashReceived: 150000, change: 42000 },
  ],
};

function renderPage(path = '/pos/receipts') {
  render(
    <MemoryRouter initialEntries={[path]}>
      <PosReceiptsPage item={POS_NAVIGATION[1]} />
    </MemoryRouter>,
  );
}

beforeEach(() => {
  listOrders.mockReset().mockResolvedValue({ content: [order] });
  getOrder.mockReset().mockResolvedValue(order);
  request.mockReset();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('loads POS receipts for the active branch and prints persisted order details', async () => {
  const print = vi.fn();
  vi.stubGlobal('print', print);
  renderPage();
  await waitFor(() =>
    expect(listOrders).toHaveBeenCalledWith(
      { branchId: 1, channel: 'POS', page: 0, size: 20 },
      expect.any(AbortSignal),
    ),
  );
  fireEvent.click(await screen.findByRole('button', { name: /POS-GM001-20261116-0042/ }));
  await waitFor(() => expect(getOrder).toHaveBeenCalledWith(42, expect.any(AbortSignal)));
  expect(await screen.findByRole('article', { name: `Hóa đơn ${order.code}` })).toBeTruthy();
  expect(screen.getByText('Trần Thu Ngân')).toBeTruthy();
  expect(screen.getByText(/Lê Hoàng Mai/)).toBeTruthy();
  expect(screen.getByText(/KM-SUA/)).toBeTruthy();
  expect(screen.getByText(/DON-8K/)).toBeTruthy();
  expect(screen.getAllByText('108.000 ₫').length).toBeGreaterThan(0);
  expect(screen.getByText('150.000 ₫')).toBeTruthy();
  expect(screen.getByText('42.000 ₫')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'In hóa đơn' }));
  expect(print).toHaveBeenCalledOnce();
});

it('opens a completed receipt directly and retries a failed API request', async () => {
  getOrder.mockRejectedValueOnce({ status: 500, message: 'Lỗi máy chủ' });
  renderPage('/pos/receipts?orderId=42');
  expect(await screen.findByText('Lỗi hệ thống')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }));
  expect(await screen.findByRole('article', { name: `Hóa đơn ${order.code}` })).toBeTruthy();
  expect(getOrder).toHaveBeenCalledTimes(2);
  expect(listOrders).not.toHaveBeenCalled();
});

it('loads another page of receipts using the API page parameter', async () => {
  listOrders.mockResolvedValue({ content: [order], totalPages: 3 });
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Sau' }));
  await waitFor(() =>
    expect(listOrders).toHaveBeenLastCalledWith(
      { branchId: 1, channel: 'POS', page: 1, size: 20 },
      expect.any(AbortSignal),
    ),
  );
  expect(await screen.findByText('Trang 2/3')).toBeTruthy();
});

it('searches receipts on the server by order code or customer phone', async () => {
  listOrders.mockResolvedValue({ content: [order], totalPages: 3 });
  renderPage();
  fireEvent.click(await screen.findByRole('button', { name: 'Sau' }));
  await screen.findByText('Trang 2/3');
  fireEvent.change(screen.getByRole('textbox', { name: 'Tìm hóa đơn' }), {
    target: { value: '  0900000000  ' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Tìm kiếm' }));
  await waitFor(() =>
    expect(listOrders).toHaveBeenLastCalledWith(
      { branchId: 1, channel: 'POS', q: '0900000000', page: 0, size: 20 },
      expect.any(AbortSignal),
    ),
  );
});

it('opens the linked customer summary, scopes totals to the active POS branch, and returns to the receipt', async () => {
  request
    .mockResolvedValueOnce({
      page: 0,
      size: 100,
      totalElements: 4,
      totalPages: 2,
      content: [order, { ...order, id: 43, code: 'POS-43', total: 80000 }],
    })
    .mockResolvedValueOnce({
      page: 1,
      size: 100,
      totalElements: 4,
      totalPages: 2,
      content: [
        {
          ...order,
          id: 44,
          code: 'OTHER-BRANCH',
          branch: { id: 2, code: 'GM-002', name: 'Quận 2' },
        },
        { ...order, id: 45, code: 'ONLINE', channel: 'WEB' },
      ],
    });
  renderPage('/pos/receipts?orderId=42');
  fireEvent.click(await screen.findByRole('button', { name: 'Xem tổng hợp hóa đơn' }));
  expect(await screen.findByText('188.000 ₫')).toBeTruthy();
  expect(screen.getByText('Giá trị hóa đơn gốc, chưa trừ tiền trả hàng')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'OTHER-BRANCH' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'ONLINE' })).toBeNull();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request).toHaveBeenCalledWith(
    '/customers/{customerId}/orders',
    'get',
    expect.objectContaining({
      path: { customerId: 7 },
      query: { page: 0, size: 100 },
    }),
  );
  getOrder.mockResolvedValueOnce({ ...order, id: 43, code: 'POS-43', total: 80000 });
  fireEvent.click(screen.getByRole('button', { name: 'POS-43' }));
  expect(await screen.findByRole('article')).toBeTruthy();
  expect(getOrder).toHaveBeenLastCalledWith(43, expect.any(AbortSignal));
  fireEvent.click(screen.getByRole('button', { name: 'Tổng hợp hóa đơn' }));
  expect(await screen.findByRole('heading', { name: 'Tổng hợp hóa đơn theo khách' })).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Quay lại' }));
  expect(await screen.findByRole('article', { name: `Hóa đơn ${order.code}` })).toBeTruthy();
});

it('hides the summary action for walk-in receipts', async () => {
  getOrder.mockResolvedValue({ ...order, customer: null });
  renderPage('/pos/receipts?orderId=42');
  await screen.findByRole('article');
  expect(screen.queryByRole('button', { name: 'Xem tổng hợp hóa đơn' })).toBeNull();
});

it('retries a failed customer history request without showing a partial total', async () => {
  request
    .mockRejectedValueOnce({ status: 500, message: 'Lỗi lịch sử' })
    .mockResolvedValueOnce({ page: 0, size: 100, totalElements: 0, totalPages: 0, content: [] });
  renderPage('/pos/receipts?customerId=7');
  expect(await screen.findByText('Lỗi lịch sử')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }));
  expect(await screen.findByText('Chưa có hóa đơn POS tại chi nhánh này')).toBeTruthy();
});

it('paginates the visible receipts while keeping the total across all pages', async () => {
  const content = Array.from({ length: 21 }, (_, index) => ({
    ...order,
    id: index + 1,
    code: `POS-${index + 1}`,
    total: 1000,
  }));
  request.mockResolvedValue({ page: 0, size: 100, totalElements: 21, totalPages: 1, content });
  renderPage('/pos/receipts?customerId=7');
  expect(await screen.findByText('21.000 ₫')).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'POS-21' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Sau' }));
  expect(screen.getByRole('button', { name: 'POS-21' })).toBeTruthy();
  expect(screen.getByText('21.000 ₫')).toBeTruthy();
  expect(request).toHaveBeenCalledTimes(1);
});

it('includes returned POS receipts at their original value and opens their details', async () => {
  const returned = { ...order, id: 46, code: 'POS-46', status: 'RETURNED' };
  request.mockResolvedValue({
    page: 0,
    size: 100,
    totalElements: 1,
    totalPages: 1,
    content: [returned],
  });
  getOrder.mockResolvedValue(returned);
  renderPage('/pos/receipts?customerId=7');
  expect(await screen.findByText('Đã trả hàng')).toBeTruthy();
  expect(screen.getAllByText('108.000 ₫').length).toBeGreaterThan(0);
  fireEvent.click(screen.getByRole('button', { name: 'POS-46' }));
  expect(await screen.findByRole('article', { name: 'Hóa đơn POS-46' })).toBeTruthy();
  expect(screen.getByText('Đã trả hàng')).toBeTruthy();
});
