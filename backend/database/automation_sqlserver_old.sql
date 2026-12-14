/* =============================================================================
   BP Portal - database tables (SQL Server)
   Database: WhatsApp_Sender_Demo  (same database as the WhatsApp tool, see WhatsApp\config.py)

   Run this whole file once in SSMS (or let the portal run it: it runs automatically on start).
   Safe to run again: every table is created only if it does not exist yet, and default
   settings are added only if they are missing (your saved values are not changed).
   ============================================================================= */

/* ---------------------------------------------------------------------------
   1. Login users for the BP Portal (Settings -> Change Password / Users)
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PortalUsers', 'U') IS NULL
CREATE TABLE dbo.PortalUsers (
    UserKey      NVARCHAR(40)  NOT NULL PRIMARY KEY,   -- username in lowercase (login ignores case)
    Username     NVARCHAR(40)  NOT NULL,
    PasswordHash NVARCHAR(255) NOT NULL,               -- hashed, never the real password
    CreatedAt    DATETIME2(0)  NOT NULL DEFAULT GETDATE(),
    UpdatedAt    DATETIME2(0)  NULL
);
GO

/* ---------------------------------------------------------------------------
   2. Automatic Time Setup (Settings -> Automatic Time Setup)
      One row per setting. Times are stored in MINUTES.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.AutomationSettings', 'U') IS NULL
CREATE TABLE dbo.AutomationSettings (
    SettingKey   NVARCHAR(50)  NOT NULL PRIMARY KEY,
    SettingValue NVARCHAR(100) NOT NULL,
    Description  NVARCHAR(300) NULL,
    UpdatedAt    DATETIME2(0)  NOT NULL DEFAULT GETDATE(),
    UpdatedBy    NVARCHAR(40)  NULL
);
GO

-- Default values (added only when missing)
MERGE dbo.AutomationSettings AS t
USING (VALUES
    ('checkin.enabled',        '1',   'Web Checkin: auto check-in when web check-in opens (1 = on, 0 = off)'),
    ('checkin.after_open_min', '5',   'Web Checkin: start check-in this many minutes after check-in opens'),
    ('checkin.retry_min',      '60',  'Web Checkin: if the open time is not known, check again every N minutes'),
    ('bp.enabled',             '1',   'Boarding Pass: re-check "Not Available" boarding passes (1 = on, 0 = off)'),
    ('bp.after_checkin_min',   '20',  'Boarding Pass: after web check-in is done (Automatic upload), download after N minutes'),
    ('bp.interval_min',        '60',  'Boarding Pass: check again every N minutes'),
    ('bp.max_checks',          '24',  'Boarding Pass: stop after this many automatic checks'),
    ('waas.enabled',           '1',   'WhatsApp (WaaS): send automatically after a boarding pass is downloaded (1 = on, 0 = off)'),
    ('waas.delay_min',         '10',  'WhatsApp (WaaS): send this many minutes after the boarding pass is downloaded'),
    ('waas.enabled_at',        '',    'WhatsApp (WaaS): only Excel files saved after this time are sent automatically (set when switched on)'),
    ('flown.enabled',          '1',   'Flown: check Flown / Un-Flown automatically after departure (1 = on, 0 = off)'),
    ('flown.after_dep_min',    '180', 'Flown: check this many minutes after the flight departure time'),
    ('flown.retry_min',        '60',  'Flown: if the check fails, try again after N minutes'),
    ('flown.max_checks',       '3',   'Flown: stop after this many tries')
) AS s (SettingKey, SettingValue, Description)
ON t.SettingKey = s.SettingKey
WHEN NOT MATCHED THEN
    INSERT (SettingKey, SettingValue, Description) VALUES (s.SettingKey, s.SettingValue, s.Description);
GO

/* ---------------------------------------------------------------------------
   3. Records (Settings -> Records): every automatic action that happened
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.AutomationLog', 'U') IS NULL
CREATE TABLE dbo.AutomationLog (
    Id        BIGINT IDENTITY(1,1) PRIMARY KEY,
    LoggedAt  DATETIME2(0)   NOT NULL DEFAULT GETDATE(),
    Module    NVARCHAR(20)   NOT NULL,     -- checkin | bp | waas | flown
    Ref       NVARCHAR(200)  NULL,         -- PNR / Last Name, or Excel file name
    Action    NVARCHAR(60)   NOT NULL,     -- Scheduled | Started | Done | Failed | Sent | ...
    Detail    NVARCHAR(1000) NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_AutomationLog_LoggedAt')
CREATE INDEX IX_AutomationLog_LoggedAt ON dbo.AutomationLog (LoggedAt DESC);
GO

/* ---------------------------------------------------------------------------
   4. WhatsApp (WaaS) auto-send: which "Success Download BP" Excel files were handled
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.AutoWaasFiles', 'U') IS NULL
CREATE TABLE dbo.AutoWaasFiles (
    Id          INT IDENTITY(1,1) PRIMARY KEY,
    FileName    NVARCHAR(260) NOT NULL,
    FileTime    DATETIME2(0)  NOT NULL,     -- when the Excel was saved (boarding pass download time)
    Status      NVARCHAR(20)  NOT NULL,     -- Sent | Partly Sent | Nothing To Send | Failed
    SentCount   INT           NOT NULL DEFAULT 0,
    FailedCount INT           NOT NULL DEFAULT 0,
    Detail      NVARCHAR(1000) NULL,
    ProcessedAt DATETIME2(0)  NOT NULL DEFAULT GETDATE(),
    CONSTRAINT UQ_AutoWaasFiles UNIQUE (FileName, FileTime)
);
GO

/* ---------------------------------------------------------------------------
   5. Flown auto-check queue: one row per passenger / sector whose boarding pass was
      downloaded. DepartureAt is read from the boarding pass PDF.
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.FlownSchedule', 'U') IS NULL
CREATE TABLE dbo.FlownSchedule (
    Id            INT IDENTITY(1,1) PRIMARY KEY,
    PNR           NVARCHAR(10)  NOT NULL,
    LastName      NVARCHAR(60)  NOT NULL,
    PassengerName NVARCHAR(120) NULL,
    Sector        NVARCHAR(20)  NULL,
    Flight        NVARCHAR(20)  NULL,
    DepartureAt   DATETIME2(0)  NOT NULL,
    PdfFile       NVARCHAR(260) NULL,
    Status        NVARCHAR(20)  NOT NULL DEFAULT 'Pending',   -- Pending | Done | Failed
    Attempts      INT           NOT NULL DEFAULT 0,
    NextCheckAt   DATETIME2(0)  NULL,          -- set after a failed try (retry time)
    Result        NVARCHAR(40)  NULL,          -- FLOWN | UN-FLOWN | PARTIAL | ...
    ResultDetail  NVARCHAR(1000) NULL,
    CheckedAt     DATETIME2(0)  NULL,
    CreatedAt     DATETIME2(0)  NOT NULL DEFAULT GETDATE(),
    CONSTRAINT UQ_FlownSchedule UNIQUE (PNR, LastName, Sector, DepartureAt)
);
GO

-- Flown queue: passenger first name (Records page matching)
IF COL_LENGTH('dbo.FlownSchedule', 'FirstName') IS NULL
    ALTER TABLE dbo.FlownSchedule ADD FirstName NVARCHAR(60) NULL;
GO

/* ---------------------------------------------------------------------------
   6. Records page: every uploaded file (Web Checkin / Boarding Pass, Excel or Single Upload)
      FileId is generated automatically (1001, 1002, ...).
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.UploadFiles', 'U') IS NULL
CREATE TABLE dbo.UploadFiles (
    FileId     INT IDENTITY(1001,1) PRIMARY KEY,
    FileName   NVARCHAR(260) NOT NULL,
    Kind       NVARCHAR(20)  NOT NULL,     -- checkin | bp
    UploadedAt DATETIME2(0)  NOT NULL DEFAULT GETDATE(),
    PaxCount   INT           NOT NULL DEFAULT 0,
    BatchId    NVARCHAR(20)  NULL
);
GO

-- Passengers (Excel rows) of each uploaded file
IF OBJECT_ID('dbo.UploadPassengers', 'U') IS NULL
CREATE TABLE dbo.UploadPassengers (
    Id        INT IDENTITY(1,1) PRIMARY KEY,
    FileId    INT           NOT NULL REFERENCES dbo.UploadFiles(FileId) ON DELETE CASCADE,
    RowNo     INT           NULL,
    PNR       NVARCHAR(10)  NOT NULL,
    FirstName NVARCHAR(60)  NOT NULL DEFAULT '',
    LastName  NVARCHAR(60)  NOT NULL,
    Sector    NVARCHAR(20)  NULL,
    Phone     NVARCHAR(20)  NULL
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_UploadPassengers_PNR')
CREATE INDEX IX_UploadPassengers_PNR ON dbo.UploadPassengers (PNR);
GO

/* ---------------------------------------------------------------------------
   7. Latest status of each passenger in every step (Records page columns).
      Status: Success | Pending | Failed   (Flown: Flown | UnFlown | Pending | Failed)
      Remark: the reason (shown when you click Failed).
   --------------------------------------------------------------------------- */
IF OBJECT_ID('dbo.PassengerTrack', 'U') IS NULL
CREATE TABLE dbo.PassengerTrack (
    PNR           NVARCHAR(10)   NOT NULL,
    FirstName     NVARCHAR(60)   NOT NULL DEFAULT '',
    LastName      NVARCHAR(60)   NOT NULL,
    CheckinStatus NVARCHAR(20)   NULL, CheckinRemark NVARCHAR(1000) NULL, CheckinAt DATETIME2(0) NULL,
    BpStatus      NVARCHAR(20)   NULL, BpRemark      NVARCHAR(1000) NULL, BpAt      DATETIME2(0) NULL,
    WaasStatus    NVARCHAR(20)   NULL, WaasRemark    NVARCHAR(1000) NULL, WaasAt    DATETIME2(0) NULL,
    FlownStatus   NVARCHAR(20)   NULL, FlownRemark   NVARCHAR(1000) NULL, FlownAt   DATETIME2(0) NULL,
    CONSTRAINT PK_PassengerTrack PRIMARY KEY (PNR, LastName, FirstName)
);
GO

/* ---------------------------------------------------------------------------
   Useful queries
   --------------------------------------------------------------------------- */
-- SELECT * FROM dbo.AutomationSettings ORDER BY SettingKey;
-- UPDATE dbo.AutomationSettings SET SettingValue = '30', UpdatedAt = GETDATE() WHERE SettingKey = 'bp.interval_min';
-- SELECT TOP 200 * FROM dbo.AutomationLog ORDER BY Id DESC;
-- SELECT * FROM dbo.FlownSchedule WHERE Status = 'Pending' ORDER BY DepartureAt;
-- SELECT * FROM dbo.AutoWaasFiles ORDER BY ProcessedAt DESC;
-- Records page (one line per passenger of a file):
-- SELECT f.FileId, f.FileName, f.UploadedAt, f.PaxCount, p.PNR, p.FirstName, p.LastName,
--        t.CheckinStatus, t.BpStatus, t.WaasStatus, t.FlownStatus
-- FROM dbo.UploadFiles f JOIN dbo.UploadPassengers p ON p.FileId = f.FileId
-- LEFT JOIN dbo.PassengerTrack t ON t.PNR = p.PNR AND t.LastName = p.LastName
-- ORDER BY f.FileId DESC, p.RowNo;

-- Flown queue: Automatic upload "Set Time" values (NULL = use Settings) + Forced (1 = run even if Flown is off)
IF COL_LENGTH('dbo.FlownSchedule', 'AfterDepMin') IS NULL
    ALTER TABLE dbo.FlownSchedule ADD AfterDepMin INT NULL, RetryMin INT NULL, MaxChecks INT NULL,
                                      Forced BIT NOT NULL CONSTRAINT DF_FlownSchedule_Forced DEFAULT 0;
GO

-- Records: Manual / Automatic (Default Time / Set Time) + the times used
IF COL_LENGTH('dbo.UploadFiles', 'RunMode') IS NULL
    ALTER TABLE dbo.UploadFiles ADD RunMode NVARCHAR(20) NULL, RunTimes NVARCHAR(1000) NULL;
GO
IF COL_LENGTH('dbo.AutomationLog', 'RunMode') IS NULL
    ALTER TABLE dbo.AutomationLog ADD RunMode NVARCHAR(20) NULL;
GO

-- Records -> Retry: Web Checkin-kku email theva
IF COL_LENGTH('dbo.UploadPassengers', 'Email') IS NULL
    ALTER TABLE dbo.UploadPassengers ADD Email NVARCHAR(120) NULL;
GO
