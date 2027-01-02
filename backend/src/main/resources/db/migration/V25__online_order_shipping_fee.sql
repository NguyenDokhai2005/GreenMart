ALTER TABLE sales_order
    ADD COLUMN shipping_fee BIGINT NOT NULL DEFAULT 0 CHECK (shipping_fee >= 0);

ALTER TABLE sales_order
    DROP CONSTRAINT IF EXISTS chk_total_eq_subtotal_minus_discount;

ALTER TABLE sales_order
    ADD CONSTRAINT chk_total_eq_subtotal_minus_discount_plus_shipping
        CHECK (total = subtotal - discount + shipping_fee);
