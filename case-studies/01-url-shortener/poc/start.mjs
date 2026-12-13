import { randomBytes } from 'node:crypto';
import sql from 'mssql';
import { buildServer } from './http.mjs';
import { appOrigin } from './origin.mjs';

const { SQL_HOST, SQL_DATABASE, AZURE_CLIENT_ID, WRITE_TOKEN_DIGEST, PORT } = process.env;
if (!SQL_HOST || !SQL_DATABASE || !AZURE_CLIENT_ID ||
    !/^[a-f0-9]{64}$/.test(WRITE_TOKEN_DIGEST ?? '')) {
  throw new Error('Missing PoC settings (SQL, managed identity, hostname, or write-token digest)');
}

const alphabet = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';
function newCode() {
  let id = randomBytes(8).readBigUInt64BE();
  let code = '';
  while (id > 0n) {
    code = alphabet[Number(id % 62n)] + code;
    id /= 62n;
  }
  return code.padStart(11, '0');
}

let connection;
function getPool() {
  if (!connection) {
    const pool = new sql.ConnectionPool({
      server: SQL_HOST,
      database: SQL_DATABASE,
      authentication: { type: 'azure-active-directory-msi-app-service', options: { clientId: AZURE_CLIENT_ID } },
      options: { encrypt: true, trustServerCertificate: false },
      connectionTimeout: 10_000,
      requestTimeout: 8_000,
      pool: { min: 0, max: 4, idleTimeoutMillis: 10_000 },
    });
    pool.on('error', error => console.error('SQL pool error', { code: error.code }));
    connection = pool.connect().catch(error => {
      connection = undefined;
      throw error;
    });
  }
  return connection;
}

const repository = {
  async create(key, hash, input) {
    for (let attempt = 0; ; attempt++) {
      try {
        const pool = await getPool();
        const result = await pool.request()
          .input('requestKey', sql.VarChar(96), key)
          .input('requestHash', sql.Binary(32), hash)
          .input('shortCode', sql.VarChar(11), newCode())
          .input('destination', sql.NVarChar(2048), input.url)
          .input('expiresAt', sql.DateTime2(3), input.expiresAt)
          .execute('dbo.CreateShortUrl');
        return result.recordset[0];
      } catch (error) {
        if (error.number === 51001) return { conflict: true };
        if (error.number === 51002) return { invalidExpiration: true };
        // Only a rolled-back deadlock or uniqueness violation gets an immediate in-process retry.
        if (attempt >= 2 || ![1205, 2601, 2627].includes(error.number)) throw error;
        await new Promise(resolve => setTimeout(resolve, (attempt + 1) * 25));
      }
    }
  },
  async lookup(code) {
    const pool = await getPool();
    const result = await pool.request().input('shortCode', sql.VarChar(11), code).execute('dbo.LookupShortUrl');
    return result.recordset[0];
  },
};

buildServer({
  repository,
  baseUrl: appOrigin(process.env),
  digest: Buffer.from(WRITE_TOKEN_DIGEST, 'hex'),
}).listen(PORT || 8080, '0.0.0.0');
