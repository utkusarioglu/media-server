Push-Location "D:\Dev\Projects\media-server"
try
{
  Write-Host "Running in: $pwd"
  python src\media_server -m "D:\\Downloads\\qBittorent"
}
finally
{
  Pop-Location
}
