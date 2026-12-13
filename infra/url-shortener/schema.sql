SET XACT_ABORT ON;

IF OBJECT_ID(N'dbo.UrlMapping', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.UrlMapping (
        shortCode varchar(11) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        destination nvarchar(2048) NOT NULL,
        expiresAt datetime2(3) NOT NULL
    );
END;

IF OBJECT_ID(N'dbo.CreateRequest', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.CreateRequest (
        requestKey varchar(96) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
        requestHash binary(32) NOT NULL,
        shortCode varchar(11) COLLATE Latin1_General_100_BIN2 NOT NULL REFERENCES dbo.UrlMapping(shortCode)
    );
END;
GO

CREATE OR ALTER PROCEDURE dbo.CreateShortUrl
    @requestKey varchar(96),
    @requestHash binary(32),
    @shortCode varchar(11),
    @destination nvarchar(2048),
    @expiresAt datetime2(3)
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @oldHash binary(32), @oldCode varchar(11), @oldExpiresAt datetime2(3);
    BEGIN TRY
        BEGIN TRANSACTION;
        -- A key-range lock serializes concurrent creates of the same previously missing key.
        SELECT @oldHash = requestHash, @oldCode = shortCode
        FROM dbo.CreateRequest WITH (UPDLOCK, HOLDLOCK)
        WHERE requestKey = @requestKey;

        IF @oldHash IS NOT NULL
        BEGIN
            IF @oldHash <> @requestHash
                THROW 51001, 'Idempotency key reused for different content.', 1;
            SELECT @oldExpiresAt = expiresAt FROM dbo.UrlMapping WHERE shortCode = @oldCode;
            COMMIT;
            SELECT @oldCode AS shortCode, @oldExpiresAt AS expiresAt, CAST(1 AS bit) AS replayed;
            RETURN;
        END;

        DECLARE @now datetime2(3) = SYSUTCDATETIME();
        SET @expiresAt = COALESCE(@expiresAt, DATEADD(day, 1, @now));
        IF @expiresAt <= @now OR @expiresAt > DATEADD(day, 1, @now)
            THROW 51002, 'Expiration must be within one day.', 1;

        INSERT dbo.UrlMapping (shortCode, destination, expiresAt) VALUES (@shortCode, @destination, @expiresAt);
        INSERT dbo.CreateRequest (requestKey, requestHash, shortCode) VALUES (@requestKey, @requestHash, @shortCode);
        COMMIT;
        SELECT @shortCode AS shortCode, @expiresAt AS expiresAt, CAST(0 AS bit) AS replayed;
    END TRY
    BEGIN CATCH
        IF XACT_STATE() <> 0 ROLLBACK;
        THROW;
    END CATCH;
END;
GO

CREATE OR ALTER PROCEDURE dbo.LookupShortUrl
    @shortCode varchar(11)
AS
BEGIN
    SET NOCOUNT ON;
    SELECT destination, CAST(CASE WHEN expiresAt <= SYSUTCDATETIME() THEN 1 ELSE 0 END AS bit) AS expired
    FROM dbo.UrlMapping
    WHERE shortCode = @shortCode;
END;
GO
