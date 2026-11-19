"""Index metadata shared by the offline tools, search nodes, and proxy."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


# These fields let the proxy verify replicas from the manifest alone.
class IndexIdentity(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)

    schema_version: int = Field(ge=1, le=1)
    index_id: str
    index_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    index_type: Literal["ivf_flat"]
    dimension: int = Field(gt=0)
    metric: Literal["l2", "inner_product"]
    normalization: Literal["none", "l2_unit"]
    id_mapping: Literal["base_row_zero_based"]
    dataset_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def check_identity(self):
        if self.index_id != "sha256:" + self.index_sha256:
            raise ValueError("index_id must identify the serialized index checksum")
        return self


class IndexManifest(IndexIdentity):
    model_config = ConfigDict(extra="forbid")

    vector_count: int = Field(ge=10)
    nlist: int = Field(gt=0)
