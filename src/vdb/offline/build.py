"""Train one immutable IVF-Flat index and verify it through the shared core."""

from pathlib import Path

import faiss
import numpy as np

from vdb.search_core.index import IndexManifest, SearchCore, load_index
from vdb.search_core.preprocessing import prepare_vectors
from .artifacts import checksum, load_prepared, source_records, stage, write_json
from .datasets import open_source
from .prepare import compare_neighbors


def build(config):
    prepared = load_prepared(config.paths.prepared)
    output = Path(config.paths.index)
    upstream = {"prepared_stage_id": prepared["stage"]["stage_id"],
                "prepared_stage_sha256": checksum(Path(config.paths.prepared) / "stage.json")}
    with stage(output, "build", config, upstream):
        data = prepared["dataset"]
        if config.dataset.profile != data["profile"]:
            raise ValueError("Configured profile conflicts with prepared dataset")
        source = open_source(config.dataset.profile, config.dataset.source_path)
        sources = source_records(source)
        if sources != data["source_files"]:
            raise ValueError("Source files or paths differ from prepared dataset")
        spec = source.profile
        if (spec.dimension != data["dimension"] or spec.metric != data["metric"]
                or spec.normalization != data["normalization"]):
            raise ValueError("Prepared metadata conflicts with source profile")
        if config.build.training_count > spec.training_count:
            raise ValueError("Requested more training rows than the separate training source contains")
        training_ids = np.random.Generator(np.random.PCG64(config.build.seed)).choice(
            spec.training_count, size=config.build.training_count, replace=False).astype(np.int64)
        np.save(output / "training-ids.npy", training_ids, allow_pickle=False)
        training = prepare_vectors(source.read_training(training_ids), spec.normalization)
        metric = faiss.METRIC_L2 if spec.metric == "l2" else faiss.METRIC_INNER_PRODUCT
        quantizer = faiss.IndexFlatL2(spec.dimension) if spec.metric == "l2" else faiss.IndexFlatIP(spec.dimension)
        index = faiss.IndexIVFFlat(quantizer, spec.dimension, config.build.nlist, metric)
        index.cp.seed, index.cp.niter, index.cp.nredo = config.build.seed, config.build.iterations, 1
        index.cp.verbose = False
        print(f"Training {config.build.nlist} clusters on {len(training_ids)} training vectors...", flush=True)
        index.train(training)
        del training
        for start in range(0, spec.base_count, config.build.block_rows):
            index.add(prepare_vectors(source.read_base(slice(start, start + config.build.block_rows)), spec.normalization))
        path = output / "index.faiss"
        faiss.write_index(index, str(path))
        digest = checksum(path)
        manifest = IndexManifest(schema_version=1, index_id="sha256:" + digest, index_sha256=digest,
                                 index_type="ivf_flat", dimension=spec.dimension, vector_count=spec.base_count,
                                 nlist=config.build.nlist, metric=spec.metric, normalization=spec.normalization,
                                 id_mapping="base_row_zero_based", dataset_id=data["dataset_id"])
        pending = output / "index-manifest.pending.json"
        write_json(pending, manifest.model_dump())
        reloaded = load_index(path, pending)
        original = SearchCore(index, manifest)
        checks = []
        for query_id in prepared["validation"]["query_ids"]:
            query = original.prepare_query(prepared["queries"][query_id])
            before = original.search(query, nprobe=min(8, config.build.nlist))
            after = reloaded.search(query, nprobe=min(8, config.build.nlist))
            if before.ids != after.ids or not np.array_equal(before.distances, after.distances):
                raise ValueError("Save/reload changed search results")
            all_clusters = reloaded.search(query, nprobe=config.build.nlist)
            exact_check = compare_neighbors(source, prepared["queries"][query_id],
                                            prepared["truth"][query_id], all_clusters.ids)
            checks.append({"query_id": query_id, "save_reload_passed": True,
                           "nprobe_nlist": exact_check})
        passed = all(item["nprobe_nlist"]["passed"] for item in checks)
        write_json(output / "checks.json", {"schema_version": 1, "passed": passed, "checks": checks,
                   "trained": bool(index.is_trained), "vector_count": int(index.ntotal),
                   "training_source_role": "base" if config.dataset.profile == "glove100" else "training", "training_settings": config.build.model_dump(),
                   "training_source_sha256": sources["training"]["sha256"], "nredo": 1})
        if not passed:
            raise ValueError("Full-probe search failed exact verification")
        if sources != source_records(source):
            raise ValueError("Source files changed during index construction")
        # Publish the service-facing manifest only after every check succeeds.
        pending.replace(output / "index-manifest.json")
    return output
