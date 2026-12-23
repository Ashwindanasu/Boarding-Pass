<?php
// AshFlyer: boarding pass PDF upload from the office PC (backend/bp_storage.py).
// Saves to bp_files/<code>/<name>.pdf and returns its https link (WhatsApp downloads the PDF from it).
// Only the SHA-256 hash of the upload key is here; the key itself is in backend/.env (SERVER_UPLOAD_KEY).
header('Content-Type: application/json');
header('Cache-Control: no-store');
$KEY_HASH = '28da8220b58a10c0a0282718c9331c4dca1db2bfae33842faa00e8350741be4c';

function out($code, $data) { http_response_code($code); echo json_encode($data); exit; }

$key = isset($_SERVER['HTTP_X_UPLOAD_KEY']) ? $_SERVER['HTTP_X_UPLOAD_KEY'] : '';
if ($key === '' || !hash_equals($KEY_HASH, hash('sha256', $key))) out(403, array('ok' => false, 'error' => 'Wrong upload key'));

$dir = __DIR__ . '/bp_files';
if (isset($_GET['ping'])) {
    if (!is_dir($dir)) @mkdir($dir, 0755, true);
    $w = is_dir($dir) && is_writable($dir);
    out($w ? 200 : 500, array('ok' => $w, 'message' => $w ? 'Server ready' : 'bp_files folder is not writable'));
}
if ($_SERVER['REQUEST_METHOD'] !== 'POST') out(405, array('ok' => false, 'error' => 'POST only'));

$code = isset($_POST['code']) ? $_POST['code'] : '';
$name = isset($_POST['name']) ? $_POST['name'] : '';
$name = trim(preg_replace('/[^A-Za-z0-9 ._()\-]/', '_', basename($name)), ' .');
if (!preg_match('/^[a-f0-9]{16}$/', $code)) out(400, array('ok' => false, 'error' => 'Bad code'));
if ($name === '' || strtolower(substr($name, -4)) !== '.pdf') out(400, array('ok' => false, 'error' => 'Only .pdf files'));
if (!isset($_FILES['file']) || $_FILES['file']['error'] !== UPLOAD_ERR_OK) out(400, array('ok' => false, 'error' => 'No file (upload error)'));
if ($_FILES['file']['size'] > 20 * 1024 * 1024) out(400, array('ok' => false, 'error' => 'File too big'));
$fh = fopen($_FILES['file']['tmp_name'], 'rb'); $head = fread($fh, 5); fclose($fh);
if ($head !== '%PDF-') out(400, array('ok' => false, 'error' => 'Not a PDF'));

$sub = $dir . '/' . $code;
if (!is_dir($sub) && !@mkdir($sub, 0755, true)) out(500, array('ok' => false, 'error' => 'Cannot create folder on server'));
if (!@move_uploaded_file($_FILES['file']['tmp_name'], $sub . '/' . $name)) out(500, array('ok' => false, 'error' => 'Cannot save file on server'));

$scheme = 'https';
$host = $_SERVER['HTTP_HOST'];
$base = rtrim(dirname($_SERVER['SCRIPT_NAME']), '/\\');
out(200, array('ok' => true, 'url' => $scheme . '://' . $host . $base . '/bp_files/' . $code . '/' . rawurlencode($name)));
