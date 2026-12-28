import sys
from pathlib import Path

import requests
from dotenv import dotenv_values

username = 'r14r'
token = dotenv_values(Path(__file__).resolve().parent.parent / '.env').get('PYTHONANYWHERE_API_TOKEN')
if not token:
    sys.exit('Set PYTHONANYWHERE_API_TOKEN in .env.')

response = requests.get(
    'https://www.pythonanywhere.com/api/v0/user/{username}/cpu/'.format(
        username=username
    ),
    headers={'Authorization': 'Token {token}'.format(token=token)}
)
if response.status_code == 200:
    print('CPU quota info:')
    print(response.content)
else:
    print('Got unexpected status code {}: {!r}'.format(response.status_code, response.content))
