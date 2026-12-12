"""Entry point: Launches the Google Drive Manager Flask web application."""

import argparse
import os

from rich.console import Console
from rich.traceback import install as install_rich_traceback

import config
from app import create_app
from app.auth import is_authenticated

install_rich_traceback()
console = Console()

app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description='Run Google Drive Manager local web app.')
    parser.add_argument('--host', default=config.HOST, help=f'Bind host (default: {config.HOST})')
    parser.add_argument('--port', type=int, default=config.PORT, help=f'Bind port (default: {config.PORT})')
    parser.add_argument('--waitress', action='store_true', help='Serve using Waitress WSGI server')
    parser.add_argument('--debug', action='store_true', help='Enable Flask debug mode')
    args = parser.parse_args()

    os.makedirs(config.DOWNLOADS_ROOT, exist_ok=True)

    if not os.path.exists(config.CLIENT_SECRETS_FILE):
        console.print(
            f'[yellow]Notice:[/yellow] {config.CLIENT_SECRETS_FILE} not found. '
            'Place your Google Cloud Desktop App OAuth JSON there before signing in.'
        )

    if is_authenticated():
        console.print('[green]OAuth status:[/green] Cached token ready.')
    else:
        console.print('[yellow]OAuth status:[/yellow] Not signed in. Click "Sign in with Google" in the UI.')

    console.print(f'[bold cyan]Starting Google Drive Manager at http://{args.host}:{args.port}[/bold cyan]')

    if args.waitress:
        from waitress import serve
        serve(app, host=args.host, port=args.port, threads=8)
    else:
        app.run(host=args.host, port=args.port, threaded=True, debug=args.debug)


if __name__ == '__main__':
    main()
