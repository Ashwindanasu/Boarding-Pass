-- =============================================================
-- WhatsApp Sender Tool - MySQL / MariaDB (XAMPP) schema
-- Database: aeropass (created automatically by dbconn.py)
-- SAFE TO RE-RUN: never drops a table or deletes data.
-- db.init_db() runs this file at every app start.
-- View the data: http://localhost/phpmyadmin -> aeropass
-- (Do not put semicolons inside comments: the file is split on them.)
-- =============================================================

-- ---------- Mapping (WaaS product / MapId / API URL) ----------
CREATE TABLE IF NOT EXISTS whatsappsender_accounts (
    Id              INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    ProductName     VARCHAR(200)    NOT NULL,
    MappingID       VARCHAR(100)    NOT NULL,
    APIURL          VARCHAR(500)    NOT NULL,
    CreatedDate     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY UQ_Mappings_MappingID (MappingID)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------- Boarding pass PDFs (any file name) ----------
CREATE TABLE IF NOT EXISTS whatsappsender_pdfs (
    Id              INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    FileName        VARCHAR(300)    NOT NULL,
    FilePath        VARCHAR(500)    NOT NULL,
    SPNR            VARCHAR(20)     NULL,
    TravelDate      DATE            NULL,
    Sector          VARCHAR(20)     NULL,
    LastName        VARCHAR(100)    NULL,
    Last5Digits     VARCHAR(5)      NULL,
    IsSent          TINYINT(1)      NOT NULL DEFAULT 0,
    UploadedDate    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY UQ_BoardingPasses_FileName (FileName),
    KEY IX_BoardingPasses_SpnrKey (SPNR, Last5Digits, IsSent)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------- Each Excel upload ----------
CREATE TABLE IF NOT EXISTS whatsappsender_excel_uploads (
    Id              INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    BatchGuid       CHAR(36)        NOT NULL,
    FileName        VARCHAR(300)    NULL,
    TotalRecords    INT             NOT NULL DEFAULT 0,
    UploadedDate    DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------- Rows of each Excel upload ----------
CREATE TABLE IF NOT EXISTS whatsappsender_excel_rows (
    Id                      INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    BatchId                 INT NOT NULL,
    RowNo                   INT NULL,                 -- Excel row number (for "Row 7: ..." messages)
    FirstName               VARCHAR(100) NULL,
    LastName                VARCHAR(100) NULL,
    PhoneNumber             VARCHAR(20)  NULL,
    PdfFileName             VARCHAR(300) NULL,        -- PDF named in the Excel "File Name" column
    SPNR                    VARCHAR(20)  NULL,        -- PNR
    Sector                  VARCHAR(50)  NULL,
    FromSector              VARCHAR(20)  NULL,
    TravelDate              DATE         NULL,
    MatchedBoardingPassId   INT NULL,
    IsMatched               TINYINT(1) NOT NULL DEFAULT 0,
    Status                  VARCHAR(20) NOT NULL DEFAULT 'Pending',  -- Pending / Sent / Failed
    KEY IX_ExcelRecords_BatchId (BatchId),
    KEY IX_ExcelRecords_MatchedBP (MatchedBoardingPassId),
    CONSTRAINT FK_ExcelRecords_Batch FOREIGN KEY (BatchId) REFERENCES whatsappsender_excel_uploads (Id),
    CONSTRAINT FK_ExcelRecords_BoardingPass FOREIGN KEY (MatchedBoardingPassId) REFERENCES whatsappsender_pdfs (Id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------- Every WhatsApp message sent ----------
CREATE TABLE IF NOT EXISTS whatsappsender_history (
    Id              INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    FirstName       VARCHAR(100) NULL,
    LastName        VARCHAR(100) NULL,
    PhoneNumber     VARCHAR(20)  NULL,
    Content         LONGTEXT     NULL,
    PdfFileName     VARCHAR(300) NULL,
    ProductName     VARCHAR(200) NULL,
    MappingID       VARCHAR(100) NULL,
    Status          VARCHAR(20)  NULL,                -- Success / Failed
    SentDate        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    SPNR            VARCHAR(20)  NULL,                -- PNR of the passenger
    KEY IX_SentMessages_SentDate (SentDate),
    KEY IX_SentMessages_PdfFileName (PdfFileName)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------- Upgrades for tables created by an older version (MariaDB IF NOT EXISTS) ----------
ALTER TABLE whatsappsender_pdfs ADD COLUMN IF NOT EXISTS SPNR VARCHAR(20) NULL;
ALTER TABLE whatsappsender_excel_rows ADD COLUMN IF NOT EXISTS RowNo INT NULL;
ALTER TABLE whatsappsender_excel_rows ADD COLUMN IF NOT EXISTS PdfFileName VARCHAR(300) NULL;
ALTER TABLE whatsappsender_excel_rows ADD COLUMN IF NOT EXISTS SPNR VARCHAR(20) NULL;
ALTER TABLE whatsappsender_history ADD COLUMN IF NOT EXISTS SPNR VARCHAR(20) NULL;

-- Backfill the PNR of older messages from the Excel row with the same PDF name
-- (space / hyphen / underscore treated the same). Only fills empty values.
UPDATE whatsappsender_history sm
SET    sm.SPNR = (
    SELECT x.SPNR
    FROM   whatsappsender_excel_rows x
    WHERE  x.SPNR IS NOT NULL AND x.SPNR <> ''
      AND  UPPER(REPLACE(REPLACE(x.PdfFileName, ' ', '_'), '-', '_'))
         = UPPER(REPLACE(REPLACE(sm.PdfFileName, ' ', '_'), '-', '_'))
    ORDER BY x.Id DESC
    LIMIT 1
)
WHERE  (sm.SPNR IS NULL OR sm.SPNR = '')
  AND  EXISTS (
    SELECT 1 FROM whatsappsender_excel_rows x
    WHERE  x.SPNR IS NOT NULL AND x.SPNR <> ''
      AND  UPPER(REPLACE(REPLACE(x.PdfFileName, ' ', '_'), '-', '_'))
         = UPPER(REPLACE(REPLACE(sm.PdfFileName, ' ', '_'), '-', '_'))
);

-- Table descriptions (shown in phpMyAdmin)
ALTER TABLE whatsappsender_accounts COMMENT = 'WhatsApp: WaaS account settings (product / map id)';
ALTER TABLE whatsappsender_pdfs COMMENT = 'WhatsApp: boarding pass PDFs in the folder and whether each was sent';
ALTER TABLE whatsappsender_excel_uploads COMMENT = 'WhatsApp: Excel files uploaded on the Send Message page';
ALTER TABLE whatsappsender_excel_rows COMMENT = 'WhatsApp: rows of those Excel files and their send status';
ALTER TABLE whatsappsender_history COMMENT = 'WhatsApp: every message sent (History page)';


-- Company ID (each company sees only its own WhatsApp uploads / history). Old rows = TeSePr.
ALTER TABLE whatsappsender_excel_uploads ADD COLUMN IF NOT EXISTS CompanyId VARCHAR(16) NOT NULL DEFAULT 'TESEPR';
ALTER TABLE whatsappsender_history ADD COLUMN IF NOT EXISTS CompanyId VARCHAR(16) NOT NULL DEFAULT 'TESEPR';
ALTER TABLE whatsappsender_history ADD INDEX IF NOT EXISTS IX_SentMessages_Company (CompanyId);
