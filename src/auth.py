"""
Veeva Vault authentication and session management.
Handles authentication, session refresh, and 401 error recovery.
"""

import logging
from functools import wraps
from typing import Callable, Optional

import requests

from .utils import mask_sensitive_data, retry_with_backoff


class AuthenticationError(Exception):
    """Raised when authentication fails."""
    pass


class VeevaAuthManager:
    """
    Manages Veeva Vault authentication and session lifecycle.
    Provides automatic session refresh on 401 errors.
    """

    def __init__(self, vault_url: str, username: str, password: str, api_version: str):
        """
        Initialize authentication manager.

        Args:
            vault_url: Base Vault URL (e.g., https://your-vault.veevavault.com)
            username: Vault username
            password: Vault password
            api_version: API version (e.g., v24.1)
        """
        self.vault_url = vault_url.rstrip('/')
        self.username = username
        self.password = password
        self.api_version = api_version
        self.session_id: Optional[str] = None
        self.logger = logging.getLogger("vault_export")

    @property
    def base_url(self) -> str:
        """Get base API URL."""
        return f"{self.vault_url}/api/{self.api_version}"

    @property
    def auth_url(self) -> str:
        """Get authentication endpoint URL."""
        return f"{self.base_url}/auth"

    def authenticate(self) -> str:
        """
        Authenticate with Veeva Vault and obtain session ID.

        Returns:
            Session ID token

        Raises:
            AuthenticationError: If authentication fails
        """
        self.logger.info(f"Authenticating to Veeva Vault as {self.username}")

        # Prepare authentication request
        payload = {
            "username": self.username,
            "password": self.password
        }

        try:
            response = requests.post(
                self.auth_url,
                data=payload,
                headers={"Content-Type": "application/x-www-form-urlencoded"}
            )

            # Log request (with masked password)
            masked_payload = mask_sensitive_data(str(payload))
            self.logger.debug(f"Auth request: POST {self.auth_url}, payload: {masked_payload}")

            response.raise_for_status()
            data = response.json()

            # Check response status
            if data.get("responseStatus") != "SUCCESS":
                error_msg = data.get("errors", [{}])[0].get("message", "Unknown error")
                raise AuthenticationError(f"Authentication failed: {error_msg}")

            # Extract session ID
            session_id = data.get("sessionId")
            if not session_id:
                raise AuthenticationError("No session ID in authentication response")

            self.session_id = session_id
            self.logger.info("Authentication successful")
            self.logger.debug(f"Session ID obtained: {mask_sensitive_data(f'sessionId={session_id}')}")

            return session_id

        except requests.RequestException as e:
            self.logger.error(f"Authentication request failed: {e}")
            raise AuthenticationError(f"Failed to authenticate: {e}")

    def get_session_id(self) -> str:
        """
        Get current session ID. Authenticates if not already authenticated.

        Returns:
            Valid session ID

        Raises:
            AuthenticationError: If authentication fails
        """
        if not self.session_id:
            self.authenticate()
        return self.session_id

    def refresh_session(self) -> str:
        """
        Force re-authentication to get a new session ID.

        Returns:
            New session ID

        Raises:
            AuthenticationError: If authentication fails
        """
        self.logger.info("Refreshing session (re-authenticating)")
        self.session_id = None
        return self.authenticate()

    def get_auth_headers(self) -> dict[str, str]:
        """
        Get authentication headers for API requests.

        Returns:
            Dictionary with Authorization header
        """
        return {
            "Authorization": self.get_session_id()
        }

    def make_request(
        self,
        method: str,
        url: str,
        auto_retry_401: bool = True,
        **kwargs
    ) -> requests.Response:
        """
        Make an authenticated API request with automatic 401 handling.

        Args:
            method: HTTP method (GET, POST, etc.)
            url: Full URL or path relative to base_url
            auto_retry_401: Automatically re-authenticate and retry on 401
            **kwargs: Additional arguments to pass to requests

        Returns:
            Response object

        Raises:
            requests.RequestException: If request fails after retry
        """
        # Build full URL if relative path provided
        if not url.startswith("http"):
            url = f"{self.base_url}{url}"

        # Add auth headers
        headers = kwargs.pop("headers", {})
        headers.update(self.get_auth_headers())

        # Make request
        self.logger.debug(f"{method.upper()} {url}")
        response = requests.request(method, url, headers=headers, **kwargs)

        # Handle 401 Unauthorized
        if response.status_code == 401 and auto_retry_401:
            self.logger.warning("Received 401 Unauthorized - refreshing session and retrying")
            self.refresh_session()

            # Retry with new session
            headers.update(self.get_auth_headers())
            response = requests.request(method, url, headers=headers, **kwargs)

        return response


def requires_auth(func: Callable) -> Callable:
    """
    Decorator to ensure authentication before method execution.
    Automatically handles 401 errors and re-authenticates.
    """
    @wraps(func)
    def wrapper(self, *args, **kwargs):
        if not hasattr(self, 'auth'):
            raise AttributeError(f"{self.__class__.__name__} requires 'auth' attribute")

        # Ensure we have a session
        self.auth.get_session_id()

        # Execute the function
        return func(self, *args, **kwargs)

    return wrapper
