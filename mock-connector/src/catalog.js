import pg from 'pg';

// A dedicated read-only account is required; never use the application DB owner.
export function createCatalog(env = process.env) {
  if (!env.CATALOG_DB_USER || !env.CATALOG_DB_PASSWORD) return null;
  const pool = new pg.Pool({ host: env.CATALOG_DB_HOST || 'postgres', port: Number(env.CATALOG_DB_PORT || 5432),
    database: env.CATALOG_DB_NAME || 'greenmart', user: env.CATALOG_DB_USER, password: env.CATALOG_DB_PASSWORD,
    max: 2, connectionTimeoutMillis: 4000, statement_timeout: 4000,
    options: '-c default_transaction_read_only=on' });
  return async channel => {
    const { rows } = await pool.query(`SELECT cp.external_sku AS "externalSku", p.sku AS "internalSku",
      p.id AS "productId", p.name, p.unit, p.sale_price AS "unitPrice"
      FROM channel_product cp JOIN sales_channel sc ON sc.id=cp.channel_id
      JOIN product p ON p.id=cp.product_id
      WHERE sc.code=$1 AND p.is_active=true ORDER BY p.name, cp.external_sku`, [channel]);
    return rows.map(row => ({ ...row, productId: Number(row.productId), unitPrice: Number(row.unitPrice) }));
  };
}
