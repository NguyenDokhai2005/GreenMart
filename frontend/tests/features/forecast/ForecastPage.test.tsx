import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../../src/api/client';
import ForecastPage from '../../../src/features/forecast/ForecastPage';

const { getForecast, getReplenishment, listInventory, scopeState } = vi.hoisted(() => ({
  getForecast: vi.fn(),
  getReplenishment: vi.fn(),
  listInventory: vi.fn(),
  scopeState: {
    branchId: 7,
    branches: [{ id: 7, code: 'GM-007', name: 'Quận 7' }],
    canPickAll: false,
    pickAll: vi.fn(),
    scope: { kind: 'branch', branch: { id: 7, code: 'GM-007', name: 'Quận 7' } },
  },
}));

vi.mock('../../../src/features/inventory/inventoryApi', () => ({
  getReplenishment,
  listInventory,
}));

vi.mock('../../../src/features/forecast/forecastApi', () => ({
  getForecast,
}));

vi.mock('../../../src/components/charts/ForecastAreaChart', () => ({
  default: ({ data, horizon }: { data: readonly unknown[]; horizon: 7 | 30 }) => (
    <div
      role="group"
      aria-label={`Biểu đồ dự báo nhu cầu ${horizon} ngày`}
      data-point-count={data.length}
    />
  ),
}));

vi.mock('../../../src/layouts/operations/useOperationsScope', () => ({
  useOperationsScope: () => scopeState,
}));

const inventoryItem = {
  branch: { id: 7, code: 'GM-007', name: 'Quận 7' },
  productId: 11,
  sku: 'MILK-01',
  productName: 'Sữa tươi',
  unit: 'hộp',
  onHand: 2,
  reserved: 0,
  available: 2,
  reorderPoint: 5,
  stockStatus: 'LOW',
  version: 1,
  updatedAt: '2026-11-20T08:00:00+07:00',
};

function forecastPoints(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    date: new Date(Date.UTC(2026, 10, 21 + index)).toISOString().slice(0, 10),
    predictedQty: 2,
    actualQty: null,
  }));
}

const forecastResponse = {
  runId: 5,
  cutoffDate: '2026-11-20',
  generatedAt: '2026-11-20T08:00:00+07:00',
  modelVersion: 'model-v2',
  branch: inventoryItem.branch,
  productId: inventoryItem.productId,
  sku: inventoryItem.sku,
  productName: inventoryItem.productName,
  unit: inventoryItem.unit,
  horizons: [
    {
      horizon: 7,
      totalPredictedQty: 14,
      points: forecastPoints(7),
    },
    {
      horizon: 30,
      totalPredictedQty: 60,
      points: forecastPoints(30),
    },
  ],
};

describe('ForecastPage', () => {
  beforeEach(() => {
    listInventory.mockResolvedValue({
      content: [inventoryItem],
      page: 0,
      size: 10,
      totalElements: 1,
      totalPages: 1,
    });
    getReplenishment.mockResolvedValue({
      branchId: 7,
      productId: 11,
      available: 2,
      incoming: 0,
      reorderPoint: 5,
      safetyStock: 2,
      forecastDemand: 4,
      packSize: 1,
      suggestedQuantity: 6,
    });
    getForecast.mockResolvedValue(forecastResponse);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('shows replenishment without loading the daily forecast in the warehouse view', async () => {
    render(
      <MemoryRouter>
        <ForecastPage suggestionsOnly />
      </MemoryRouter>,
    );
    expect(await screen.findByText('Sữa tươi')).toBeTruthy();
    expect(getReplenishment).toHaveBeenCalledWith(7, 11, expect.anything());
    expect(getForecast).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: '30 ngày' })).toBeNull();
  });

  it('loads live inventory forecasts and switches the displayed horizon', async () => {
    render(
      <MemoryRouter>
        <ForecastPage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Sữa tươi' })).toBeTruthy();
    expect(screen.queryByRole('link', { name: 'Xem tồn kho' })).toBeNull();
    expect(await screen.findByText(/SKU MILK-01/)).toBeTruthy();
    expect(screen.getByText(/Model model-v2/)).toBeTruthy();
    expect(screen.getAllByText('6').length).toBeGreaterThan(0);
    expect(listInventory).toHaveBeenCalledWith(
      { branchId: 7, q: undefined, stockStatus: undefined, page: 0, size: 10 },
      expect.anything(),
    );
    expect(getReplenishment).toHaveBeenCalledWith(7, 11, expect.anything());
    await waitFor(() => {
      expect(getForecast).toHaveBeenCalledWith({ branchId: 7, productId: 11 }, expect.anything());
    });
    const sevenDayChart = await screen.findByRole('group', {
      name: 'Biểu đồ dự báo nhu cầu 7 ngày',
    });
    expect(sevenDayChart.getAttribute('data-point-count')).toBe('7');

    fireEvent.click(screen.getByRole('button', { name: '30 ngày' }));
    const thirtyDayChart = await screen.findByRole('group', {
      name: 'Biểu đồ dự báo nhu cầu 30 ngày',
    });
    expect(thirtyDayChart.getAttribute('data-point-count')).toBe('30');
    expect(getForecast).toHaveBeenCalledTimes(1);
  });

  it('loads the forecast for both horizons when replenishment demand is null', async () => {
    getReplenishment.mockResolvedValueOnce({
      branchId: 7,
      productId: 11,
      available: 2,
      incoming: 0,
      reorderPoint: null,
      safetyStock: null,
      forecastDemand: null,
      packSize: 1,
      suggestedQuantity: null,
    });

    render(
      <MemoryRouter>
        <ForecastPage />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: 'Sữa tươi' })).toBeTruthy();
    const sevenDayChart = await screen.findByRole('group', {
      name: 'Biểu đồ dự báo nhu cầu 7 ngày',
    });
    expect(sevenDayChart.getAttribute('data-point-count')).toBe('7');
    expect(getForecast).toHaveBeenCalledWith({ branchId: 7, productId: 11 }, expect.anything());

    fireEvent.click(screen.getByRole('button', { name: '30 ngày' }));
    const thirtyDayChart = await screen.findByRole('group', {
      name: 'Biểu đồ dự báo nhu cầu 30 ngày',
    });
    expect(thirtyDayChart.getAttribute('data-point-count')).toBe('30');
    expect(screen.queryByText('Chưa có dữ liệu dự báo cho sản phẩm này')).toBeNull();
  });

  it('shows an empty forecast state when the forecast API returns 404', async () => {
    getForecast.mockRejectedValueOnce(new ApiError('Not found', 404));

    render(
      <MemoryRouter>
        <ForecastPage />
      </MemoryRouter>,
    );

    expect(await screen.findByText('Chưa có dữ liệu dự báo cho sản phẩm này')).toBeTruthy();
    expect(getForecast).toHaveBeenCalledWith({ branchId: 7, productId: 11 }, expect.anything());
  });

  it('does not show an empty placeholder while the inventory request is pending', async () => {
    listInventory.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          setTimeout(
            () =>
              resolve({
                content: [inventoryItem],
                page: 0,
                size: 10,
                totalElements: 1,
                totalPages: 1,
              }),
            100,
          );
        }),
    );

    render(
      <MemoryRouter>
        <ForecastPage />
      </MemoryRouter>,
    );

    expect(screen.queryByText('Chọn một sản phẩm có dự báo ở bảng bên dưới')).toBeNull();
    expect(await screen.findByRole('heading', { name: 'Sữa tươi' })).toBeTruthy();
  });
});
