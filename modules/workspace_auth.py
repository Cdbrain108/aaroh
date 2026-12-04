"""Protect remote workspace/worker operations; local development stays loopback-only."""
import hmac
import os
from urllib.parse import urlsplit
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse


def allowed_origins():
    return [value.strip().rstrip('/') for value in os.getenv(
        'AUTOAPPLY_ALLOWED_ORIGINS', 'https://autoapply-jobs.web.app,https://autoapply-jobs.firebaseapp.com').split(',') if value.strip()]


def install_workspace_auth(app):
    from fastapi.middleware.cors import CORSMiddleware
    app.add_middleware(WorkspaceAuthMiddleware)
    # Outer CORS middleware handles preflight, including error responses.
    app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(),
                       allow_credentials=False, allow_methods=['GET','POST','HEAD','OPTIONS'],
                       allow_headers=['Authorization','Content-Type'])


class WorkspaceAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        # Actions that require authentication (token or loopback)
        is_write = request.method not in {'GET', 'HEAD', 'OPTIONS'}
        is_sensitive_path = request.url.path.startswith((
            '/api/sessions',
            '/api/apply_',
            '/api/record_dom_',
            '/api/send_hr_',
            '/api/open_chrome_setup',
            '/api/verify_links',
            '/api/run_scout',
            '/api/search_linkedin',
            '/live_application/'
        ))
        
        # Only require auth for mutating operations or sensitive automation actions
        private = request.url.path.startswith(('/api/', '/live_application/'))
        
        if private:
            client = request.client.host if request.client else ''
            local = client in {'127.0.0.1', '::1', 'testclient'}
            token = os.getenv('AUTOAPPLY_ACCESS_TOKEN', '')
            supplied = request.headers.get('authorization', '').removeprefix('Bearer ')
            authenticated = bool(token and hmac.compare_digest(supplied, token))
            if not authenticated and (not local or token):
                return JSONResponse({'detail':'Workspace authentication required.'}, status_code=401)
            origin = request.headers.get('origin')
            if request.method not in {'GET','HEAD','OPTIONS'} and origin:
                if urlsplit(origin).netloc != request.url.netloc and not (authenticated and origin.rstrip('/') in allowed_origins()):
                    return JSONResponse({'detail':'Cross-origin action rejected.'}, status_code=403)
                    
        response = await call_next(request)
        if request.url.path.startswith(('/api/', '/live_application/')):
            response.headers['Cache-Control'] = 'no-store'
        return response
