"""Independent cleanup probes for consumers whose behavior the upstream PR did not test."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from django.contrib.auth.backends import ModelBackend
from django.shortcuts import aget_list_or_404
from django.test import SimpleTestCase

from .models import SimpleModel


class Cursor:
    def __init__(self, exc):
        self.closed = False
        self.exc = exc

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise self.exc

    async def aclose(self):
        self.closed = True


class CleanupContract(SimpleTestCase):
    async def test_queryset_partial_consumption(self):
        for lookups in ((), ("relatedmodel_set",)):
            with self.subTest(prefetch=bool(lookups)):
                done = []

                async def rows(completed):
                    try:
                        yield 1
                        yield 2
                    finally:
                        completed.append(True)

                inner = rows(done)
                queryset = SimpleModel.objects.all().prefetch_related(*lookups)
                queryset._iterable_class = Mock(return_value=inner)
                with patch(
                    "django.db.models.query.aprefetch_related_objects", new_callable=AsyncMock
                ):
                    items = queryset.aiterator(chunk_size=1)
                    self.assertEqual(await anext(items), 1)
                    await items.aclose()
                    self.assertEqual(done, [True])

    async def test_auth_error(self):
        rows = Cursor(ValueError("broken row"))
        fake = SimpleNamespace(is_active=True, is_anonymous=False, is_superuser=False)
        permissions = Mock()
        permissions.values_list.return_value.order_by.return_value = rows
        backend = ModelBackend()
        with patch.object(backend, "_get_user_permissions", return_value=permissions):
            with self.assertRaisesRegex(ValueError, "broken row"):
                await backend.aget_user_permissions(fake)
        self.assertTrue(rows.closed)

    async def test_shortcut_cancellation(self):
        rows = Cursor(asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await aget_list_or_404(SimpleNamespace(filter=lambda: rows))
        self.assertTrue(rows.closed)
