"""
Comprehensive Test Suite for Lobby Service

This module provides complete test coverage for the MongoDB-backed Lobby Service.
"""

# Module structure:
# - conftest.py: Pytest fixtures and configuration
# - test_models.py: Pydantic model validation tests
# - test_service.py: LobbyService business logic tests
# - test_endpoints.py: FastAPI endpoint tests
# - test_integration.py: End-to-end integration tests
# - pytest.ini: Pytest configuration

# To run all tests:
#   pytest tests/ -v
#
# To run specific test file:
#   pytest tests/test_service.py -v
#
# To run specific test class:
#   pytest tests/test_service.py::TestCreateLobby -v
#
# To run specific test:
#   pytest tests/test_service.py::TestCreateLobby::test_create_lobby_success -v
#
# To run with coverage:
#   pytest tests/ --cov=. --cov-report=html
