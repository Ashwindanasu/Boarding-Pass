-- =============================================================================
-- AeroPass - database tables (XAMPP MySQL / MariaDB)
-- Database: aeropass   (see dbconn.py, view it at http://localhost/phpmyadmin)
--
-- Runs automatically when the apps start. Safe to run again: tables are created only if
-- they do not exist yet, and default settings are added only if they are missing.
-- =============================================================================

-- 1. Login users for the portal (Settings -> Change Password / Users)
CREATE TABLE IF NOT EXISTS settings_users (
    UserKey      VARCHAR(40)  NOT NULL PRIMARY KEY,          -- username in lowercase
    Username     VARCHAR(40)  NOT NULL,
    PasswordHash VARCHAR(255) NOT NULL,                      -- hashed, never the real password
    CreatedAt    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UpdatedAt    DATETIME     NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Automatic Time Setup (Settings -> Automatic Time Setup). Times are in MINUTES.
CREATE TABLE IF NOT EXISTS settings_options (
    SettingKey   VARCHAR(50)  NOT NULL PRIMARY KEY,
    SettingValue VARCHAR(100) NOT NULL,
    Description  VARCHAR(300) NULL,
    UpdatedAt    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UpdatedBy    VARCHAR(40)  NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO settings_options (SettingKey, SettingValue, Description) VALUES
    ('checkin.enabled',        '1',   'Web Checkin: auto check-in when web check-in opens (1 = on, 0 = off)'),
    ('checkin.after_open_min', '5',   'Web Checkin: start check-in this many minutes after check-in opens'),
    ('checkin.retry_min',      '60',  'Web Checkin: if it is still not open, check again every N minutes'),
    ('checkin.parallel',       '1',   'Web Checkin: maximum Chrome windows checking bookings at the same time'),
    ('bp.enabled',             '1',   'Boarding Pass: re-check Not Available boarding passes (1 = on, 0 = off)'),
    ('bp.after_checkin_min',   '20',  'Boarding Pass: after web check-in is done (Automatic upload), download after N minutes'),
    ('bp.interval_min',        '60',  'Boarding Pass: check again every N minutes'),
    ('bp.max_checks',          '24',  'Boarding Pass: stop after this many automatic checks'),
    ('bp.parallel',            '2',   'Boarding Pass: maximum Chrome windows checking bookings at the same time'),
    ('waas.enabled',           '1',   'WhatsApp (WaaS): send automatically after a boarding pass is downloaded (1 = on, 0 = off)'),
    ('waas.delay_min',         '10',  'WhatsApp (WaaS): send this many minutes after the boarding pass is downloaded'),
    ('waas.enabled_at',        '',    'WhatsApp (WaaS): only Excel files saved after this time are sent automatically'),
    ('flown.enabled',          '1',   'Flown: check Flown / Un-Flown automatically after departure (1 = on, 0 = off)'),
    ('flown.after_dep_min',    '180', 'Flown: check this many minutes after the flight departure time'),
    ('flown.retry_min',        '60',  'Flown: if the check fails, try again after N minutes'),
    ('wa.product',             '',    'WhatsApp Setup: Default Product (empty = built-in default)'),
    ('wa.map_id',              '',    'WhatsApp Setup: Default MapId (empty = built-in default)'),
    ('wa.bp_folder',           '',    'WhatsApp Setup: Boarding Pass Folder (empty = built-in default)'),
    ('wa.drive_folder',        '',    'WhatsApp Setup: Google Drive Folder (empty = found automatically)'),
    ('wa.demo',                '',    'WhatsApp Setup: Demo Mode 1 = only simulate sending, 0 = real sending'),
    ('airline',                'indigo', 'Airline used for check-in / boarding pass / flown (Settings > Airlines)'),
    ('ui.theme',               'light', 'Theme: light or dark (Settings > 7. Theme)'),
    ('chrome.hidden',          '0',   'Background Mode: 1 = Chrome runs hidden (off-screen), 0 = Chrome windows are shown'),
    ('flown.max_checks',       '3',   'Flown: stop after this many tries'),
    ('flown.parallel',         '10',  'Flown: maximum Chrome windows checking bookings at the same time');

-- 3. Records: every automatic action (check-in done, boarding pass downloaded, WhatsApp sent ...)
CREATE TABLE IF NOT EXISTS settings_records_activity (
    Id        BIGINT        NOT NULL AUTO_INCREMENT PRIMARY KEY,
    LoggedAt  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    Module    VARCHAR(20)   NOT NULL,                        -- checkin / bp / waas / flown / settings
    Ref       VARCHAR(200)  NULL,                            -- PNR / Last Name, or Excel file name
    Action    VARCHAR(60)   NOT NULL,
    Detail    VARCHAR(1000) NULL,
    RunMode   VARCHAR(20)   NULL,                            -- manual / auto-default / auto-set
    KEY IX_AutomationLog_LoggedAt (LoggedAt)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. WhatsApp auto-send: which Success Download BP Excel files were handled
CREATE TABLE IF NOT EXISTS whatsappsender_automatic_files (
    Id          INT           NOT NULL AUTO_INCREMENT PRIMARY KEY,
    FileName    VARCHAR(260)  NOT NULL,
    FileTime    DATETIME      NOT NULL,                      -- when the Excel was saved
    Status      VARCHAR(20)   NOT NULL,                      -- Sent / Partly Sent / Nothing To Send / Failed
    SentCount   INT           NOT NULL DEFAULT 0,
    FailedCount INT           NOT NULL DEFAULT 0,
    Detail      VARCHAR(1000) NULL,
    ProcessedAt DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY UQ_AutoWaasFiles (FileName(191), FileTime)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. Flown auto-check queue: one row per passenger / sector whose boarding pass was downloaded
CREATE TABLE IF NOT EXISTS flown_automatic_checks (
    Id            INT           NOT NULL AUTO_INCREMENT PRIMARY KEY,
    PNR           VARCHAR(10)   NOT NULL,
    LastName      VARCHAR(60)   NOT NULL,
    FirstName     VARCHAR(60)   NULL,
    PassengerName VARCHAR(120)  NULL,
    Sector        VARCHAR(20)   NOT NULL DEFAULT '',
    Flight        VARCHAR(20)   NULL,
    DepartureAt   DATETIME      NOT NULL,                    -- read from the boarding pass PDF
    PdfFile       VARCHAR(260)  NULL,
    Status        VARCHAR(20)   NOT NULL DEFAULT 'Pending',  -- Pending / Done / Failed
    Attempts      INT           NOT NULL DEFAULT 0,
    NextCheckAt   DATETIME      NULL,                        -- retry time after a failed try
    Result        VARCHAR(40)   NULL,                        -- FLOWN / UN-FLOWN / ...
    ResultDetail  VARCHAR(1000) NULL,
    CheckedAt     DATETIME      NULL,
    CreatedAt     DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    AfterDepMin   INT           NULL,                        -- Automatic Set Time (NULL = use Settings)
    RetryMin      INT           NULL,
    MaxChecks     INT           NULL,
    Forced        TINYINT(1)    NOT NULL DEFAULT 0,          -- 1 = Automatic upload, runs even if Flown is off
    UNIQUE KEY UQ_FlownSchedule (PNR, LastName, Sector, DepartureAt)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 6. Records: every uploaded file (Web Checkin / Boarding Pass / WhatsApp / Flown)
CREATE TABLE IF NOT EXISTS settings_records_files (
    FileId     INT           NOT NULL AUTO_INCREMENT PRIMARY KEY,
    FileName   VARCHAR(260)  NOT NULL,
    Kind       VARCHAR(20)   NOT NULL,                       -- checkin / bp / waas / flown
    UploadedAt DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PaxCount   INT           NOT NULL DEFAULT 0,
    BatchId    VARCHAR(20)   NULL,
    RunMode    VARCHAR(20)   NULL,                           -- manual / auto-default / auto-set
    RunTimes   VARCHAR(1000) NULL                            -- times used (JSON)
) ENGINE=InnoDB AUTO_INCREMENT=1001 DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Passengers (Excel rows) of each uploaded file
CREATE TABLE IF NOT EXISTS settings_records_passengers (
    Id        INT          NOT NULL AUTO_INCREMENT PRIMARY KEY,
    FileId    INT          NOT NULL,
    RowNo     INT          NULL,
    PNR       VARCHAR(10)  NOT NULL,
    FirstName VARCHAR(60)  NOT NULL DEFAULT '',
    LastName  VARCHAR(60)  NOT NULL,
    Sector    VARCHAR(20)  NULL,
    Phone     VARCHAR(20)  NULL,
    Email     VARCHAR(120) NULL,
    KEY IX_UploadPassengers_PNR (PNR),
    CONSTRAINT FK_UploadPassengers_File FOREIGN KEY (FileId) REFERENCES settings_records_files (FileId) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Records-la Delete panna file IDs: queue-la andha rows irundhaalum thirumba create aagaadhu
CREATE TABLE IF NOT EXISTS settings_records_deleted (
    FileId    INT      NOT NULL PRIMARY KEY,
    DeletedAt DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 7. Latest status of each passenger in every step (Records page)
--    Status: Success / Pending / Failed   (Flown: Flown / UnFlown / Pending / Failed)
CREATE TABLE IF NOT EXISTS settings_records_status (
    PNR           VARCHAR(10)   NOT NULL,
    FirstName     VARCHAR(60)   NOT NULL DEFAULT '',
    LastName      VARCHAR(60)   NOT NULL,
    CheckinStatus VARCHAR(20)   NULL, CheckinRemark VARCHAR(1000) NULL, CheckinAt DATETIME NULL,
    BpStatus      VARCHAR(20)   NULL, BpRemark      VARCHAR(1000) NULL, BpAt      DATETIME NULL,
    WaasStatus    VARCHAR(20)   NULL, WaasRemark    VARCHAR(1000) NULL, WaasAt    DATETIME NULL,
    FlownStatus   VARCHAR(20)   NULL, FlownRemark   VARCHAR(1000) NULL, FlownAt   DATETIME NULL,
    PRIMARY KEY (PNR, LastName, FirstName)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Useful queries (phpMyAdmin -> aeropass -> SQL)
--   SELECT * FROM settings_options ORDER BY SettingKey
--   SELECT * FROM settings_records_activity ORDER BY Id DESC LIMIT 200
--   SELECT f.FileId, f.FileName, f.UploadedAt, f.RunMode, p.PNR, p.FirstName, p.LastName,
--          t.CheckinStatus, t.BpStatus, t.WaasStatus, t.FlownStatus
--     FROM settings_records_files f JOIN settings_records_passengers p ON p.FileId = f.FileId
--     LEFT JOIN settings_records_status t ON t.PNR = p.PNR AND t.LastName = p.LastName
--    ORDER BY f.FileId DESC, p.RowNo

-- 7b. Every boarding pass that was ever downloaded (it is never downloaded again,
--     even if the PDF is later moved or deleted from the Boarding Pass folder)
CREATE TABLE IF NOT EXISTS boardingpass_downloaded (
    Id            INT          NOT NULL AUTO_INCREMENT PRIMARY KEY,
    PNR           VARCHAR(10)  NOT NULL,
    PassengerName VARCHAR(120) NOT NULL DEFAULT '',          -- name on the boarding pass (from the file name)
    SectorFrom    VARCHAR(5)   NOT NULL DEFAULT '',          -- departure airport of that boarding pass
    FileName      VARCHAR(260) NOT NULL,
    DownloadedAt  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY UQ_DownloadedBp (PNR, PassengerName, SectorFrom),
    KEY IX_DownloadedBp_PNR (PNR)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='Boarding passes already downloaded (PNR + passenger + sector) - never downloaded again';

-- 8. ONE report: every passenger of every uploaded Excel with all 4 step statuses + Remark.
--    Status columns show only Success / Pending / Failed  (Flown -> Success, Un-Flown -> Failed).
--    Remark = the reason of every Failed step.
--    phpMyAdmin -> aeropass -> settings_records_report  (always up to date, nothing to save)
--    Settings -> Records -> Export Excel downloads the same report.
-- Company ID of every upload (each company sees only its own data); old rows = TeSePr
ALTER TABLE settings_records_files ADD COLUMN IF NOT EXISTS CompanyId VARCHAR(16) NOT NULL DEFAULT 'TESEPR' AFTER Kind;

CREATE OR REPLACE VIEW settings_records_report AS
-- Every passenger of every uploaded Excel: 4 step statuses for THIS upload (Success / Failed / Pending / Not Processed),
-- when each step succeeded, Final Status (Completed / Incomplete) and Remark (reasons of Failed steps only).
-- Not Processed: file uploaded on a later page, Manual upload (only its own page),
-- or an earlier step of this upload was Not Processed / Failed (the chain stopped there).
SELECT
    ROW_NUMBER() OVER (ORDER BY w4.UploadedAt, w4.FileId, w4.RowNo, w4.Id) AS `S.No`,
    w4.PNR AS `PNR`,
    w4.FirstName AS `First Name`,
    w4.LastName AS `Last Name`,
    IFNULL(w4.Phone, '') AS `Phone Number`,
    IFNULL(w4.Email, '') AS `Email`,
    w4.FileName AS `File Name`,
    DATE_FORMAT(w4.UploadedAt, '%d-%m-%Y') AS `Date`,
    DATE_FORMAT(w4.UploadedAt, '%h:%i %p') AS `Time`,
    w4.f1 AS `Checkin Status`,
    IF(w4.f1 = 'Success', DATE_FORMAT(w4.a1, '%d-%m-%Y %h:%i %p'), '') AS `Checkin Date & Time`,
    w4.f2 AS `Boarding Pass Download Status`,
    IF(w4.f2 = 'Success', DATE_FORMAT(w4.a2, '%d-%m-%Y %h:%i %p'), '') AS `Boarding Pass Date & Time`,
    w4.f3 AS `Waas Status`,
    IF(w4.f3 = 'Success', DATE_FORMAT(w4.a3, '%d-%m-%Y %h:%i %p'), '') AS `Waas Date & Time`,
    w4.f4 AS `Flown Status`,
    IF(w4.f4 = 'Success', DATE_FORMAT(w4.a4, '%d-%m-%Y %h:%i %p'), '') AS `Flown Date & Time`,
    -- Completed: nothing Failed / Pending, at least one Success, and Not Processed only for steps this upload
    -- never runs (later page / Manual). Stopped or chain stopped -> Incomplete.
    -- Final Status only for uploads that run all 4 steps: Web Checkin page + Automatic (others: empty)
    CASE WHEN NOT (w4.k = 1 AND w4.RunMode LIKE 'auto%') THEN ''
         WHEN 'Failed' IN (w4.f1, w4.f2, w4.f3, w4.f4) OR 'Pending' IN (w4.f1, w4.f2, w4.f3, w4.f4) OR 'Success' NOT IN (w4.f1, w4.f2, w4.f3, w4.f4)
           OR (w4.f1 = 'Not Processed' AND (w4.n1 IS NULL OR w4.n1 = 'stop')) OR (w4.f2 = 'Not Processed' AND (w4.n2 IS NULL OR w4.n2 = 'stop')) OR (w4.f3 = 'Not Processed' AND (w4.n3 IS NULL OR w4.n3 = 'stop')) OR (w4.f4 = 'Not Processed' AND (w4.n4 IS NULL OR w4.n4 = 'stop')) THEN 'Incomplete'
         ELSE 'Completed' END AS `Final Status`,
    w4.FileId AS `File ID`,
    w4.CompanyId AS `Company ID`,
    IFNULL(CONCAT_WS(' | ', IF(w4.f1 = 'Failed', CONCAT('Check-in: ', IFNULL(NULLIF(SUBSTRING(w4.s1, LOCATE('|', w4.s1) + 1), ''), IF(SUBSTRING_INDEX(w4.s1, '|', 1) = 'UnFlown', 'Not flown', 'Failed'))), NULL), IF(w4.f2 = 'Failed', CONCAT('Boarding Pass: ', IFNULL(NULLIF(SUBSTRING(w4.s2, LOCATE('|', w4.s2) + 1), ''), IF(SUBSTRING_INDEX(w4.s2, '|', 1) = 'UnFlown', 'Not flown', 'Failed'))), NULL), IF(w4.f3 = 'Failed', CONCAT('WhatsApp: ', IFNULL(NULLIF(SUBSTRING(w4.s3, LOCATE('|', w4.s3) + 1), ''), IF(SUBSTRING_INDEX(w4.s3, '|', 1) = 'UnFlown', 'Not flown', 'Failed'))), NULL), IF(w4.f4 = 'Failed', CONCAT('Flown: ', IFNULL(NULLIF(SUBSTRING(w4.s4, LOCATE('|', w4.s4) + 1), ''), IF(SUBSTRING_INDEX(w4.s4, '|', 1) = 'UnFlown', 'Not flown', 'Failed'))), NULL)), '') AS `Remark`
FROM (SELECT w3.*, CASE WHEN w3.n4 IS NOT NULL THEN 'Not Processed' WHEN (w3.k <= 1 AND w3.f1 IN ('Not Processed', 'Failed')) OR (w3.k <= 2 AND w3.f2 IN ('Not Processed', 'Failed')) OR (w3.k <= 3 AND w3.f3 IN ('Not Processed', 'Failed')) THEN 'Not Processed' WHEN (w3.k <= 1 AND w3.f1 = 'Pending') OR (w3.k <= 2 AND w3.f2 = 'Pending') OR (w3.k <= 3 AND w3.f3 = 'Pending') THEN 'Pending' ELSE w3.b4 END AS f4 FROM (
      SELECT w2.*, CASE WHEN w2.n3 IS NOT NULL THEN 'Not Processed' WHEN (w2.k <= 1 AND w2.f1 IN ('Not Processed', 'Failed')) OR (w2.k <= 2 AND w2.f2 IN ('Not Processed', 'Failed')) THEN 'Not Processed' WHEN (w2.k <= 1 AND w2.f1 = 'Pending') OR (w2.k <= 2 AND w2.f2 = 'Pending') THEN 'Pending' ELSE w2.b3 END AS f3 FROM (
        SELECT w1.*, CASE WHEN w1.n2 IS NOT NULL THEN 'Not Processed' WHEN (w1.k <= 1 AND w1.f1 IN ('Not Processed', 'Failed')) THEN 'Not Processed' WHEN (w1.k <= 1 AND w1.f1 = 'Pending') THEN 'Pending' ELSE w1.b2 END AS f2 FROM (
          SELECT y.*, CASE WHEN y.n1 IS NOT NULL THEN 'Not Processed' ELSE y.b1 END AS f1 FROM (
            SELECT x.*, CASE WHEN SUBSTRING_INDEX(x.s1, '|', 1) IN ('Success', 'Flown') THEN 'Success' WHEN SUBSTRING_INDEX(x.s1, '|', 1) IN ('Failed', 'UnFlown') THEN 'Failed' ELSE 'Pending' END AS b1, CASE WHEN SUBSTRING_INDEX(x.s2, '|', 1) IN ('Success', 'Flown') THEN 'Success' WHEN SUBSTRING_INDEX(x.s2, '|', 1) IN ('Failed', 'UnFlown') THEN 'Failed' ELSE 'Pending' END AS b2, CASE WHEN SUBSTRING_INDEX(x.s3, '|', 1) IN ('Success', 'Flown') THEN 'Success' WHEN SUBSTRING_INDEX(x.s3, '|', 1) IN ('Failed', 'UnFlown') THEN 'Failed' ELSE 'Pending' END AS b3, CASE WHEN SUBSTRING_INDEX(x.s4, '|', 1) IN ('Success', 'Flown') THEN 'Success' WHEN SUBSTRING_INDEX(x.s4, '|', 1) IN ('Failed', 'UnFlown') THEN 'Failed' ELSE 'Pending' END AS b4, CASE WHEN x.k > 1 THEN 'page' WHEN x.k < 1 AND x.k IN (1, 2, 3) AND x.RunMode = 'manual' THEN 'manual' END AS n1, CASE WHEN x.k > 2 THEN 'page' WHEN x.k < 2 AND x.k IN (1, 2, 3) AND x.RunMode = 'manual' THEN 'manual' END AS n2, CASE WHEN x.k > 3 THEN 'page' WHEN x.k < 3 AND x.k IN (1, 2, 3) AND x.RunMode = 'manual' THEN 'manual' END AS n3, CASE WHEN x.k > 4 THEN 'page' WHEN x.k < 4 AND x.k IN (1, 2, 3) AND x.RunMode = 'manual' THEN 'manual' END AS n4
            FROM (
              -- k = page the file was uploaded on (1 Web Checkin, 2 Boarding Pass, 3 WhatsApp, 4 Flown)
              -- s1..s4 = latest 'Status|Remark' of each step for this person, a1..a4 = when it was saved
              SELECT p.Id, p.RowNo, p.PNR, p.FirstName, p.LastName, p.Phone, p.Email,
                     f.FileId, f.FileName, f.CompanyId, f.UploadedAt, f.RunMode, FIELD(f.Kind, 'checkin', 'bp', 'waas', 'flown') AS k,
                     (SELECT CONCAT(t.CheckinStatus, '|', IFNULL(t.CheckinRemark, '')) FROM settings_records_status t WHERE t.PNR = p.PNR AND t.CheckinStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.CheckinAt DESC LIMIT 1) AS s1,
                     (SELECT CONCAT(t.BpStatus, '|', IFNULL(t.BpRemark, '')) FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.BpStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.BpAt DESC LIMIT 1) AS s2,
                     (SELECT CONCAT(t.WaasStatus, '|', IFNULL(t.WaasRemark, '')) FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.WaasStatus IS NOT NULL AND (t.WaasAt IS NULL OR t.WaasAt >= f.UploadedAt) ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.WaasAt DESC LIMIT 1) AS s3,
                     (SELECT CONCAT(t.FlownStatus, '|', IFNULL(t.FlownRemark, '')) FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.FlownStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.FlownAt DESC LIMIT 1) AS s4,
                     (SELECT t.CheckinAt FROM settings_records_status t WHERE t.PNR = p.PNR AND t.CheckinStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.CheckinAt DESC LIMIT 1) AS a1,
                     (SELECT t.BpAt FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.BpStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.BpAt DESC LIMIT 1) AS a2,
                     (SELECT t.WaasAt FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.WaasStatus IS NOT NULL AND (t.WaasAt IS NULL OR t.WaasAt >= f.UploadedAt) ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.WaasAt DESC LIMIT 1) AS a3,
                     (SELECT t.FlownAt FROM settings_records_status t WHERE t.PNR = p.PNR AND t.LastName = p.LastName AND (t.FirstName = p.FirstName OR t.FirstName = '' OR p.FirstName = '') AND t.FlownStatus IS NOT NULL ORDER BY (t.LastName = p.LastName AND t.FirstName = p.FirstName) DESC, (t.LastName = p.LastName) DESC, t.FlownAt DESC LIMIT 1) AS a4
              FROM settings_records_passengers p
              JOIN settings_records_files f ON f.FileId = p.FileId
            ) x
          ) y
        ) w1
      ) w2
    ) w3
) w4;

-- Web Checkin / Boarding Pass pages: the same report, only files uploaded on that page
CREATE OR REPLACE VIEW webcheckin_records AS
SELECT r.* FROM settings_records_report r JOIN settings_records_files f ON f.FileId = r.`File ID` WHERE f.Kind = 'checkin';

CREATE OR REPLACE VIEW boardingpass_records AS
SELECT r.* FROM settings_records_report r JOIN settings_records_files f ON f.FileId = r.`File ID` WHERE f.Kind = 'bp';

-- Bookings: one row per uploaded passenger with every step (same columns as the old Boarding Pass project)
CREATE TABLE IF NOT EXISTS bookings (
  `id` int(11) NOT NULL AUTO_INCREMENT,
  `passenger_id` int(11) NOT NULL,
  `file_sno` int(11) NOT NULL DEFAULT 0,
  `file_id` int(11) NOT NULL,
  `file_name` varchar(255) NOT NULL DEFAULT '',
  `uploaded_at` datetime DEFAULT NULL,
  `name` varchar(150) NOT NULL DEFAULT '',
  `pnr` varchar(10) NOT NULL DEFAULT '',
  `last_name` varchar(100) NOT NULL DEFAULT '',
  `mobile` varchar(20) NOT NULL DEFAULT '',
  `email` varchar(150) NOT NULL DEFAULT '',
  `sector` varchar(20) NOT NULL DEFAULT '',
  `departure_time` datetime DEFAULT NULL,
  `bp_file_name` text DEFAULT NULL,
  `checkin_loop_time` text DEFAULT NULL,
  `checkin_loop_count` int(11) NOT NULL DEFAULT 0,
  `checkin_status` varchar(20) NOT NULL DEFAULT 'Pending',
  `checkin_success_time` datetime DEFAULT NULL,
  `bp_loop_time` text DEFAULT NULL,
  `bp_loop_count` int(11) NOT NULL DEFAULT 0,
  `bp_status` varchar(20) NOT NULL DEFAULT 'Pending',
  `bp_success_time` datetime DEFAULT NULL,
  `waas_loop_count` int(11) NOT NULL DEFAULT 0,
  `waas_loop_time` text DEFAULT NULL,
  `waas_status` varchar(20) NOT NULL DEFAULT '',
  `waas_success_time` datetime DEFAULT NULL,
  `flown_loop_time` text DEFAULT NULL,
  `flown_loop_count` int(11) NOT NULL DEFAULT 0,
  `flown_status` varchar(20) NOT NULL DEFAULT 'Pending',
  `flown_success_time` datetime DEFAULT NULL,
  `final_status` varchar(20) NOT NULL DEFAULT 'Pending',
  `final_time` datetime DEFAULT NULL,
  `checkin_last_at` datetime DEFAULT NULL,
  `bp_last_at` datetime DEFAULT NULL,
  `flown_last_at` datetime DEFAULT NULL,
  `waas_last_at` datetime DEFAULT NULL,
  `error_streak` int(11) NOT NULL DEFAULT 0,
  `checkin_log` text DEFAULT NULL,
  `bp_log` text DEFAULT NULL,
  `flown_log` text DEFAULT NULL,
  `waas_log` text DEFAULT NULL,
  `bp_file_paths` text DEFAULT NULL,
  `created_at` datetime NOT NULL DEFAULT current_timestamp(),
  `updated_at` datetime NOT NULL DEFAULT current_timestamp() ON UPDATE current_timestamp(),
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_passenger` (`passenger_id`),
  KEY `idx_file` (`file_id`),
  KEY `idx_pnr` (`pnr`, `last_name`),
  KEY `idx_status` (`checkin_status`, `bp_status`),
  CONSTRAINT `fk_bookings_passenger` FOREIGN KEY (`passenger_id`) REFERENCES settings_records_passengers (`Id`) ON DELETE CASCADE,
  CONSTRAINT `fk_bookings_file` FOREIGN KEY (`file_id`) REFERENCES settings_records_files (`FileId`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Table descriptions (shown in phpMyAdmin)
ALTER TABLE settings_users COMMENT = 'Portal login users (Settings -> Users / Change Password)';
ALTER TABLE settings_options COMMENT = 'Automatic Time Setup values (minutes) from Settings';
ALTER TABLE settings_records_activity COMMENT = 'Records: every automatic action with its time';
ALTER TABLE whatsappsender_automatic_files COMMENT = 'WhatsApp: Excel files sent automatically (Automatic Time Setup)';
ALTER TABLE flown_automatic_checks COMMENT = 'Flown: passengers waiting for the Flown / Un-Flown check after departure';
ALTER TABLE settings_records_files COMMENT = 'Records: every uploaded Excel / single booking, with Manual or Automatic and the times used';
ALTER TABLE settings_records_passengers COMMENT = 'Records: passengers (Excel rows) of each uploaded file';
ALTER TABLE settings_records_status COMMENT = 'Records: latest Check-in / Boarding Pass / WhatsApp / Flown status of each passenger';
ALTER TABLE bookings COMMENT = 'Bookings: every uploaded passenger with Check-in, Boarding Pass, WhatsApp and Flown status, tries and times';
