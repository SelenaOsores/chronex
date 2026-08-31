"""Reusable helpers for safe, accessible server-side pagination."""


def get_page(paginator, raw_page_number):
    """Return a valid page, treating non-numeric and negative values as page 1.

    Django's ``Paginator.get_page()`` already sends out-of-range positive
    values to the last page. Normalizing values below one first gives the
    friendlier first-page behavior expected by Chronex.
    """

    try:
        page_number = int(raw_page_number)
    except (TypeError, ValueError):
        page_number = 1

    if page_number < 1:
        page_number = 1

    return paginator.get_page(page_number)


def get_elided_page_range(page_obj):
    """Return a compact range centered on the current page."""

    return list(
        page_obj.paginator.get_elided_page_range(
            page_obj.number,
            on_each_side=2,
            on_ends=1,
        )
    )


class LenientPaginationMixin:
    """Make ``ListView`` pagination tolerant of malformed page parameters."""

    def paginate_queryset(self, queryset, page_size):
        paginator = self.get_paginator(
            queryset,
            page_size,
            orphans=self.get_paginate_orphans(),
            allow_empty_first_page=self.get_allow_empty(),
        )
        raw_page_number = self.kwargs.get(
            self.page_kwarg,
            self.request.GET.get(self.page_kwarg),
        )
        page = get_page(paginator, raw_page_number)
        return paginator, page, page.object_list, page.has_other_pages()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        page_obj = context.get("page_obj")
        if page_obj is not None:
            context["pagination_page_range"] = get_elided_page_range(page_obj)
        return context
