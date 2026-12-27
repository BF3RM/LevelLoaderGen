import os.path
from io import BytesIO
from urllib.request import Request, urlopen
from zipfile import ZipFile

# TODO: change this once there is an official download url
RIME_URL = "https://i.nofate.me/36goiuRT0V1fZWd.zip"


def get_path():
	return os.path.join(os.getcwd(), 'rime')


def is_downloaded():
	return os.path.exists(os.path.join(get_path(), 'RimeREPL.exe'))


def download():
	print("Downloading Rime...")

	# The host answers Python's default user agent with 403
	resp = urlopen(Request(RIME_URL, headers={'User-Agent': 'LevelLoaderGen'}))
	with ZipFile(BytesIO(resp.read())) as rime_zip:
		rime_zip.extractall(get_path())
