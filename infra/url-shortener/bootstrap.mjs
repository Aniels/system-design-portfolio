import { readFile } from 'node:fs/promises';
import { setTimeout } from 'node:timers/promises';
import sql from 'mssql';

const { SQL_HOST, SQL_DATABASE, SQL_APP_CLIENT_ID, SQL_BOOTSTRAP_CLIENT_ID } = process.env;
const guid = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
if (!SQL_HOST || !SQL_DATABASE || !guid.test(SQL_APP_CLIENT_ID ?? '') ||
    !guid.test(SQL_BOOTSTRAP_CLIENT_ID ?? '') ||
    SQL_APP_CLIENT_ID.toLowerCase() === SQL_BOOTSTRAP_CLIENT_ID.toLowerCase()) {
  throw new Error('Seed job requires separate bootstrap and app managed identities.');
}

const schema = await readFile(new URL('./schema.sql', import.meta.url), 'utf8');

for (let attempt = 0; ; attempt++) {
  const pool = new sql.ConnectionPool({
    server: SQL_HOST,
    database: SQL_DATABASE,
    authentication: { type: 'azure-active-directory-msi-app-service', options: { clientId: SQL_BOOTSTRAP_CLIENT_ID } },
    options: { encrypt: true, trustServerCertificate: false },
    connectionTimeout: 15_000,
    requestTimeout: 30_000,
    pool: { min: 0, max: 1 },
  });
  try {
    await pool.connect();
  } catch (error) {
    const number = error.number ?? error.originalError?.number;
    if (attempt >= 5 || (!['ETIMEOUT', 'ESOCKET'].includes(error.code) &&
        ![40613, 40197, 40501, 18456].includes(number))) throw error;
    await setTimeout(5000);
    continue;
  }
  try {
    for (const batch of schema.split(/^\s*GO\s*$/im).filter(text => text.trim())) {
      await pool.request().batch(batch);
    }
    await pool.request().input('clientId', sql.UniqueIdentifier, SQL_APP_CLIENT_ID).query(`
      DECLARE @sid binary(16) = CONVERT(binary(16), @clientId);
      IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = N'url_poc_app' AND sid <> @sid)
        THROW 51003, 'A different identity already owns the app database user.', 1;
      IF DATABASE_PRINCIPAL_ID(N'url_poc_app') IS NULL
      BEGIN
        DECLARE @statement nvarchar(200) =
          N'CREATE USER [url_poc_app] WITH SID = ' + CONVERT(varchar(34), @sid, 1) + N', TYPE = E;';
        EXEC sys.sp_executesql @statement;
      END;
      GRANT EXECUTE ON dbo.CreateShortUrl TO [url_poc_app];
      GRANT EXECUTE ON dbo.LookupShortUrl TO [url_poc_app];
    `);
    console.log('Installed the PoC schema and granted only procedure execution to the app identity.');
  } finally {
    await pool.close();
  }
  break;
}
