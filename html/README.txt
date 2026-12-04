Copy config.json (created from config_template.json: ssid, password, url of the image server, sleep in minutes)
and index.html.gz to the spiffs_image directory, then build and flash the filesystem image
(idf.py -p COMx storage-flash). Regenerate index.html.gz after editing index.html:
python -c "import gzip; open('index.html.gz','wb').write(gzip.compress(open('index.html','rb').read(), 9, mtime=0))"
