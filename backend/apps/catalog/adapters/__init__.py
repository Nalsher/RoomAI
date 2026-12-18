from ..contracts import ProductDTO, SearchRequirements


class PendingAdapter:
    """Do not convert missing integrations into successful empty searches."""

    def search(self, requirements: SearchRequirements, region: str) -> list[ProductDTO]:
        raise NotImplementedError

    def get_product(self, external_id: str, region: str) -> ProductDTO | None:
        raise NotImplementedError
