import { useEffect, useState } from 'react';
import { AsyncBlock, Button, EmptyState, Skeleton } from '../../components/ui';
import { loadCustomerOrders } from '../catalog/customerOrders';
import { money } from './posMoney';
import './customerReceiptSummary.css';

type Orders = Awaited<ReturnType<typeof loadCustomerOrders>>;
type Result = { key: string; orders?: Orders; error?: unknown };
const dateTime = new Intl.DateTimeFormat('vi-VN', {
  timeZone: 'Asia/Ho_Chi_Minh',
  dateStyle: 'short',
  timeStyle: 'short',
});

export default function CustomerReceiptSummary({
  customerId,
  branchId,
  onBack,
  onOpen,
}: {
  customerId: number;
  branchId: number;
  onBack: () => void;
  onOpen: (id: number) => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState(0);
  const [result, setResult] = useState<Result>();
  const key = `${customerId}:${branchId}:${attempt}`;
  useEffect(() => {
    const controller = new AbortController();
    void loadCustomerOrders(customerId, controller.signal).then(
      (orders) => {
        if (!controller.signal.aborted) setResult({ key, orders });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ key, error });
      },
    );
    return () => controller.abort();
  }, [customerId, key]);

  const current = result?.key === key ? result : undefined;
  // POS receipts can only be opened in the selected branch.
  const receipts = (current?.orders ?? []).filter(
    (order) =>
      order.branch.id === branchId &&
      order.channel === 'POS' &&
      (order.status === 'COMPLETED' || order.status === 'RETURNED'),
  );
  const customer = receipts.find((order) => order.customer)?.customer;
  const total = receipts.reduce((sum, order) => sum + order.total, 0);
  const pageSize = 20;
  const pages = Math.ceil(receipts.length / pageSize);
  const currentPage = Math.min(page, Math.max(0, pages - 1));

  return (
    <section className="customer-receipts" aria-labelledby="customer-receipts-title">
      <div className="customer-receipts__header">
        <div>
          <p className="customer-receipts__eyebrow">Hóa đơn · Khách hàng</p>
          <h2 id="customer-receipts-title">Tổng hợp hóa đơn theo khách</h2>
          <p>
            Hóa đơn POS hoàn tất hoặc đã trả hàng tại chi nhánh đang chọn, trong toàn bộ thời gian.
          </p>
        </div>
        <Button variant="secondary" onClick={onBack}>
          Quay lại
        </Button>
      </div>
      <AsyncBlock
        key={key}
        isLoading={!current}
        error={current?.error}
        onRetry={() => {
          setPage(0);
          setAttempt((value) => value + 1);
        }}
        skeleton={<Skeleton lines={6} />}
      >
        {current?.orders && (
          <>
            <div className="customer-receipts__stats">
              <div>
                <span>Khách hàng</span>
                <strong>{customer?.name ?? `Khách #${customerId}`}</strong>
                {customer?.phone && <small>{customer.phone}</small>}
              </div>
              <div>
                <span>Số hóa đơn</span>
                <strong>{receipts.length}</strong>
              </div>
              <div>
                <span>Tổng thanh toán trên hóa đơn</span>
                <strong>{money(total)}</strong>
                <small>Giá trị hóa đơn gốc, chưa trừ tiền trả hàng</small>
              </div>
            </div>
            {receipts.length === 0 ? (
              <EmptyState message="Chưa có hóa đơn POS tại chi nhánh này" />
            ) : (
              <>
                <div className="customer-receipts__table-wrap">
                  <table className="customer-receipts__table">
                    <thead>
                      <tr>
                        <th scope="col">Mã hóa đơn</th>
                        <th scope="col">Ngày</th>
                        <th scope="col">Chi nhánh</th>
                        <th scope="col">Trạng thái</th>
                        <th scope="col">Số tiền</th>
                      </tr>
                    </thead>
                    <tbody>
                      {receipts
                        .slice(currentPage * pageSize, (currentPage + 1) * pageSize)
                        .map((order) => (
                          <tr key={order.id}>
                            <td>
                              <button type="button" onClick={() => onOpen(order.id)}>
                                {order.code}
                              </button>
                            </td>
                            <td data-label="Ngày">
                              {dateTime.format(new Date(order.completedAt ?? order.createdAt))}
                            </td>
                            <td data-label="Chi nhánh">
                              {order.branch.code} · {order.branch.name}
                            </td>
                            <td data-label="Trạng thái">
                              {order.status === 'RETURNED' ? 'Đã trả hàng' : 'Hoàn tất'}
                            </td>
                            <td data-label="Số tiền">{money(order.total)}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
                {pages > 1 && (
                  <nav
                    className="pos-receipts__pagination"
                    aria-label="Phân trang tổng hợp hóa đơn"
                  >
                    <Button
                      variant="secondary"
                      disabled={currentPage === 0}
                      onClick={() => setPage(currentPage - 1)}
                    >
                      Trước
                    </Button>
                    <span>
                      Trang {currentPage + 1}/{pages}
                    </span>
                    <Button
                      variant="secondary"
                      disabled={currentPage + 1 >= pages}
                      onClick={() => setPage(currentPage + 1)}
                    >
                      Sau
                    </Button>
                  </nav>
                )}
              </>
            )}
          </>
        )}
      </AsyncBlock>
    </section>
  );
}
