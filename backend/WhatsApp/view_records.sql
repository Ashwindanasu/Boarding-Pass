-- =============================================================
-- WhatsApp Sender Tool - ready-made queries for phpMyAdmin (XAMPP MySQL)
-- Open http://localhost/phpmyadmin -> database "aeropass" -> SQL tab,
-- paste one query block and click Go.
-- =============================================================

USE aeropass;

-- ---------- 1. Summary counts ----------
SELECT
    (SELECT COUNT(*) FROM whatsappsender_history WHERE Status = 'Success')                    AS SentSuccess_AllTime,
    (SELECT COUNT(*) FROM whatsappsender_history WHERE Status <> 'Success')                   AS SentFailed_AllTime,
    (SELECT COUNT(*) FROM whatsappsender_history WHERE Status = 'Success'
        AND DATE(SentDate) = CURDATE())                                             AS SentSuccess_Today,
    (SELECT COUNT(*) FROM whatsappsender_pdfs)                                           AS BoardingPassPDFs,
    (SELECT COUNT(*) FROM whatsappsender_pdfs WHERE IsSent = 0)                          AS PDFsNotSentYet,
    (SELECT COUNT(*) FROM whatsappsender_excel_uploads)                                             AS ExcelUploads;

-- ---------- 2. Full send history (newest first) ----------
SELECT Id, FirstName, LastName, PhoneNumber, SPNR AS PNR, PdfFileName, ProductName,
       MappingID, Status, SentDate
FROM   whatsappsender_history
ORDER BY SentDate DESC;

-- ---------- 3. Today's sends ----------
SELECT Id, FirstName, LastName, PhoneNumber, SPNR AS PNR, PdfFileName, Status, SentDate
FROM   whatsappsender_history
WHERE  DATE(SentDate) = CURDATE()
ORDER BY SentDate DESC;

-- ---------- 4. Boarding pass PDFs (with who each was sent to) ----------
SELECT bp.Id, bp.FileName, bp.SPNR AS PNR, bp.IsSent, bp.UploadedDate, bp.FilePath,
       s.PhoneNumber AS SentTo, s.SentDate
FROM   whatsappsender_pdfs bp
LEFT JOIN whatsappsender_history s ON s.Id = (
    SELECT x.Id FROM whatsappsender_history x
    WHERE  x.PdfFileName = bp.FileName AND x.Status = 'Success'
    ORDER BY x.SentDate DESC, x.Id DESC
    LIMIT 1)
ORDER BY bp.UploadedDate DESC;

-- ---------- 5. Excel uploads ----------
SELECT b.Id, b.FileName, b.TotalRecords, b.UploadedDate,
       SUM(CASE WHEN r.Status = 'Sent'   THEN 1 ELSE 0 END) AS RowsSent,
       SUM(CASE WHEN r.Status = 'Failed' THEN 1 ELSE 0 END) AS RowsFailed
FROM   whatsappsender_excel_uploads b
LEFT JOIN whatsappsender_excel_rows r ON r.BatchId = b.Id
GROUP BY b.Id, b.FileName, b.TotalRecords, b.UploadedDate
ORDER BY b.UploadedDate DESC;

-- ---------- 6. Rows of the latest Excel with their matched PDF ----------
SELECT r.RowNo, r.FirstName, r.LastName, r.PhoneNumber, r.SPNR AS PNR, r.PdfFileName AS ExcelFileName,
       bp.FileName AS MatchedPDF, r.IsMatched, r.Status
FROM   whatsappsender_excel_rows r
LEFT JOIN whatsappsender_pdfs bp ON bp.Id = r.MatchedBoardingPassId
WHERE  r.BatchId = (SELECT MAX(Id) FROM whatsappsender_excel_uploads)
ORDER BY r.RowNo;

-- ---------- 7. Search by phone number (change the number below) ----------
SELECT Id, FirstName, LastName, PhoneNumber, SPNR AS PNR, PdfFileName, Status, SentDate
FROM   whatsappsender_history
WHERE  PhoneNumber LIKE '%9840213515%'
ORDER BY SentDate DESC;
