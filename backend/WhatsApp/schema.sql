/* =============================================================
   WhatsApp Sender Tool - MSSQL Schema
   SAFE TO RE-RUN: never drops a table or deletes data. Missing
   tables / columns / indexes are created, old columns are upgraded.

   Database name: must match SQL_DATABASE in config.py
   (default WhatsApp_Sender_Demo). For a new local SQL Server Express
   install using WaasDB, replace WhatsApp_Sender_Demo with WaasDB in
   the two lines below and set SQL_DATABASE=WaasDB.
   ============================================================= */

IF DB_ID('WhatsApp_Sender_Demo') IS NULL
    CREATE DATABASE WhatsApp_Sender_Demo;
GO

USE WhatsApp_Sender_Demo;
GO

/* ---------- Mapping (WaaS product / MapId / API URL) ---------- */
IF OBJECT_ID('dbo.Mappings', 'U') IS NULL
CREATE TABLE dbo.Mappings (
    Id              INT IDENTITY(1,1) PRIMARY KEY,
    ProductName     NVARCHAR(200)   NOT NULL,
    MappingID       NVARCHAR(100)   NOT NULL UNIQUE,
    APIURL          NVARCHAR(500)   NOT NULL,
    CreatedDate     DATETIME        NOT NULL DEFAULT GETDATE()
);
GO

/* ---------- Boarding pass PDFs (any file name) ---------- */
IF OBJECT_ID('dbo.BoardingPasses', 'U') IS NULL
CREATE TABLE dbo.BoardingPasses (
    Id              INT IDENTITY(1,1) PRIMARY KEY,
    FileName        NVARCHAR(300)   NOT NULL UNIQUE,
    FilePath        NVARCHAR(500)   NOT NULL,
    SPNR            NVARCHAR(20)    NULL,
    TravelDate      DATE            NULL,
    Sector          NVARCHAR(20)    NULL,
    LastName        NVARCHAR(100)   NULL,
    Last5Digits     NVARCHAR(5)     NULL,
    IsSent          BIT             NOT NULL DEFAULT 0,
    UploadedDate    DATETIME        NOT NULL DEFAULT GETDATE()
);
GO

IF COL_LENGTH('dbo.BoardingPasses', 'SPNR') IS NULL
    ALTER TABLE dbo.BoardingPasses ADD SPNR NVARCHAR(20) NULL;
GO

/* Old tables had these NOT NULL -> PDFs with any name format must insert */
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.BoardingPasses')
           AND name = 'TravelDate' AND is_nullable = 0)
    ALTER TABLE dbo.BoardingPasses ALTER COLUMN TravelDate DATE NULL;
GO
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.BoardingPasses')
           AND name = 'Sector' AND is_nullable = 0)
    ALTER TABLE dbo.BoardingPasses ALTER COLUMN Sector NVARCHAR(20) NULL;
GO
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.BoardingPasses')
           AND name = 'LastName' AND is_nullable = 0)
    ALTER TABLE dbo.BoardingPasses ALTER COLUMN LastName NVARCHAR(100) NULL;
GO
/* Last5Digits is in the index, so the index is dropped first (re-created below) */
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.BoardingPasses')
           AND name = 'Last5Digits' AND is_nullable = 0)
BEGIN
    IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_BoardingPasses_SpnrKey'
               AND object_id = OBJECT_ID('dbo.BoardingPasses'))
        DROP INDEX IX_BoardingPasses_SpnrKey ON dbo.BoardingPasses;
    ALTER TABLE dbo.BoardingPasses ALTER COLUMN Last5Digits NVARCHAR(5) NULL;
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_BoardingPasses_SpnrKey'
               AND object_id = OBJECT_ID('dbo.BoardingPasses'))
    CREATE INDEX IX_BoardingPasses_SpnrKey ON dbo.BoardingPasses (SPNR, Last5Digits, IsSent);
GO

/* ---------- Each Excel upload ---------- */
IF OBJECT_ID('dbo.ExcelBatches', 'U') IS NULL
CREATE TABLE dbo.ExcelBatches (
    Id              INT IDENTITY(1,1) PRIMARY KEY,
    BatchGuid       UNIQUEIDENTIFIER NOT NULL DEFAULT NEWID(),
    FileName        NVARCHAR(300),
    TotalRecords    INT             NOT NULL DEFAULT 0,
    UploadedDate    DATETIME        NOT NULL DEFAULT GETDATE()
);
GO

/* ---------- Rows of each Excel upload ---------- */
IF OBJECT_ID('dbo.ExcelRecords', 'U') IS NULL
CREATE TABLE dbo.ExcelRecords (
    Id                      INT IDENTITY(1,1) PRIMARY KEY,
    BatchId                 INT NOT NULL FOREIGN KEY REFERENCES dbo.ExcelBatches(Id),
    RowNo                   INT NULL,               -- Excel row number (for "Row 7: ..." messages)
    FirstName               NVARCHAR(100),
    LastName                NVARCHAR(100),
    PhoneNumber             NVARCHAR(20),
    PdfFileName             NVARCHAR(300) NULL,     -- PDF named in the Excel "File Name" column
    SPNR                    NVARCHAR(20) NULL,      -- PNR
    Sector                  NVARCHAR(50),
    FromSector              NVARCHAR(20),
    TravelDate              DATE,
    MatchedBoardingPassId   INT NULL FOREIGN KEY REFERENCES dbo.BoardingPasses(Id),
    IsMatched               BIT NOT NULL DEFAULT 0,
    Status                  NVARCHAR(20) NOT NULL DEFAULT 'Pending'  -- Pending / Sent / Failed
);
GO

IF COL_LENGTH('dbo.ExcelRecords', 'RowNo') IS NULL
    ALTER TABLE dbo.ExcelRecords ADD RowNo INT NULL;
GO
IF COL_LENGTH('dbo.ExcelRecords', 'PdfFileName') IS NULL
    ALTER TABLE dbo.ExcelRecords ADD PdfFileName NVARCHAR(300) NULL;
GO
IF COL_LENGTH('dbo.ExcelRecords', 'SPNR') IS NULL
    ALTER TABLE dbo.ExcelRecords ADD SPNR NVARCHAR(20) NULL;
GO

/* ---------- Every WhatsApp message sent ---------- */
IF OBJECT_ID('dbo.SentMessages', 'U') IS NULL
CREATE TABLE dbo.SentMessages (
    Id              INT IDENTITY(1,1) PRIMARY KEY,
    FirstName       NVARCHAR(100),
    LastName        NVARCHAR(100),
    PhoneNumber     NVARCHAR(20),
    Content         NVARCHAR(MAX),
    PdfFileName     NVARCHAR(300),
    ProductName     NVARCHAR(200),
    MappingID       NVARCHAR(100),
    Status          NVARCHAR(20),          -- Success / Failed
    SentDate        DATETIME NOT NULL DEFAULT GETDATE(),
    SPNR            NVARCHAR(20) NULL      -- PNR of the passenger
);
GO

IF COL_LENGTH('dbo.SentMessages', 'SPNR') IS NULL
    ALTER TABLE dbo.SentMessages ADD SPNR NVARCHAR(20) NULL;
GO

/* Backfill the PNR of older messages from the Excel row with the same PDF name
   (space / hyphen / underscore treated the same). Only fills empty values. */
UPDATE sm
SET    sm.SPNR = er.SPNR
FROM   dbo.SentMessages sm
CROSS APPLY (
    SELECT TOP 1 x.SPNR
    FROM   dbo.ExcelRecords x
    WHERE  x.SPNR IS NOT NULL AND x.SPNR <> ''
      AND  UPPER(REPLACE(REPLACE(x.PdfFileName, ' ', '_'), '-', '_'))
         = UPPER(REPLACE(REPLACE(sm.PdfFileName, ' ', '_'), '-', '_'))
    ORDER BY x.Id DESC
) er
WHERE  sm.SPNR IS NULL OR sm.SPNR = '';
GO

PRINT 'Schema is up to date.';
