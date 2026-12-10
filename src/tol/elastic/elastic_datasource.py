# SPDX-FileCopyrightText: 2022 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

from __future__ import annotations

import numbers
import random
import re
import time
import typing
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from itertools import islice
from typing import Any

from cachetools.func import ttl_cache

from caseconverter import (
    kebabcase,
    snakecase
)

from elasticsearch import (Elasticsearch, helpers)
from elasticsearch.exceptions import TransportError

from ._aggregations import ElasticAggregator
from .client import ElasticClient
from .converter import (
    ElasticApiConverter,
    ElasticUpdateInputConverter,
    ElasticUpsertInputConverter,
)
from .elastic_utils import ElasticUtils
from .filter import ElasticFilterConverter
from .parser import ElasticUpdateInputResource, ElasticUpsertInputResource
from .runtime_fields import ElasticRuntimeFields
from ..core import (
    AttributeMetadata,
    DataId,
    DataObject,
    DataSource,
    DataSourceError,
    DataSourceFilter,
    DefaultAttributeMetadata,
    GroupStatterDataLoader,
    RuntimeField
)
from ..core.operator import (
    Aggregator,
    Counter,
    Cursor,
    DetailGetter,
    Enricher,
    GroupStatter,
    LegacyAggregator,
    ListGetter,
    PageGetter,
    Provenancer,
    RelationWriteMode,
    Relational,
    Statter,
    Summariser,
    Updater,
    Upserter,
)
from ..core.operator.aggregator import AggregationResult, AggregationResultData
from ..core.operator.provenancer import ProvenanceFields
from ..core.operator.updater import DataObjectUpdate
from ..core.relationship import (
    RelationshipConfig
)
from ..core.requested_fields import ReqFieldsTree, requested_fields_to_tree

if typing.TYPE_CHECKING:
    from ..core.session import OperableSession

ElasticClientFactory = Callable[[], ElasticClient]
ElasticConverterFactory = Callable[[], ElasticApiConverter]
DataObjectConverterFactory = Callable[[], ElasticUpsertInputConverter]
DataObjectUpdateConverterFactory = Callable[[], ElasticUpdateInputConverter]


class ElasticDataSource(
    DataSource,
    Aggregator,
    ElasticAggregator,
    Cursor,
    Summariser,
    DetailGetter,
    Enricher,
    PageGetter,
    Provenancer,
    ListGetter,
    LegacyAggregator,
    Relational,
    Updater,
    Upserter,
    Counter,
    Statter,
    GroupStatter
):
    def __init__(self, config: dict,
                 client_factory: ElasticClientFactory,
                 elastic_converter_factory: ElasticConverterFactory,
                 data_object_converter_factory: DataObjectConverterFactory,
                 data_object_update_converter_factory: DataObjectUpdateConverterFactory,
                 attribute_metadata: AttributeMetadata = DefaultAttributeMetadata,
                 relationship_cfg: dict[str, RelationshipConfig] | None = None,
                 runtime_fields: dict[str, dict[str, RuntimeField]] = {},
                 provenance_fields: ProvenanceFields = {},
                 **kwargs):
        del kwargs
        super().__init__(
            config,
            expected=['uri', 'user', 'password', 'index_prefix'],
            attribute_metadata=attribute_metadata,
        )
        self._client_factory = client_factory
        self._elastic_converter_factory = elastic_converter_factory
        self._data_object_converter_factory = data_object_converter_factory
        self._data_object_update_converter_factory = data_object_update_converter_factory
        """
        relationship_cfg is also supported if we want to handle relationships
        Only FKs pointing to IDs are currently supported
        """
        attribute_metadata.host = self
        self.provenance_fields = provenance_fields
        self._initialise_elasticsearch()
        self._base_runtime_fields = ElasticRuntimeFields.convert_to_request_dict(runtime_fields)
        self.refresh_provenance_runtime_fields()
        self.__lazy = False
        self._relationship_cfg = relationship_cfg

    def refresh_provenance_runtime_fields(self) -> None:
        # Rebuild provenance runtime mappings from current index mappings.
        type(self)._get_indices.cache_clear()
        self.runtime_fields = self.__merge_nested_dicts(
            self._base_runtime_fields,
            self.__add_runtime_fields_from_provenance_fields(),
        )
        type(self).__get_attribute_types_from_host.cache_clear()

    @property
    def lazy_fetch(self) -> bool:
        """
        If `True`, enriched fields will be consulted.

        If `False`, enriched fields will be ignored, and the relation object
        directly fetched by ID, every time.
        """

        return self.__lazy

    @lazy_fetch.setter
    def lazy_fetch(self, new_val: bool) -> None:
        self.__lazy = new_val

    @property
    def _default_write_mode(self) -> RelationWriteMode:
        return RelationWriteMode.FUSED

    _SEARCH_RETRY_STATUS_CODES = (429,)
    _UPDATE_SUBMISSION_RETRY_STATUS_CODES = (429,)
    _UPDATE_RETRY_STATUS_CODES = (429, 502, 503, 504)
    # A wait for task completion that times out returns a 500 timeout_exception
    _TASK_WAIT_RETRY_STATUS_CODES = (429, 500)
    _SEARCH_MAX_RETRIES = 5
    _UPDATE_MAX_RETRIES = 5
    _TASK_WAIT_MAX_RETRIES = 15  # About 10 minutes of backoff, plus request time
    _BACKOFF_BASE_DELAY = 1.0  # seconds
    _BACKOFF_MAX_DELAY = 60.0  # seconds
    _UPDATE_MAX_CONCURRENT_TASKS = 10

    def _initialise_elasticsearch(self):
        self.es = Elasticsearch(
            self.uri,
            http_auth=(self.user, self.password),
            timeout=30,
            max_retries=10,
            retry_on_status=(429, 502, 503, 504),
            retry_on_timeout=True
        )
        self.helpers = helpers

    def __with_backoff(
        self,
        fn: Callable,
        retry_status_codes: tuple[int, ...],
        max_retries: int,
        **kwargs,
    ):
        """Call `fn(**kwargs)` with exponential backoff on the given statuses."""
        for attempt in range(max_retries + 1):
            try:
                return fn(**kwargs)
            except TransportError as exc:
                if exc.status_code not in retry_status_codes \
                        or attempt == max_retries:
                    raise
                delay = min(
                    self._BACKOFF_BASE_DELAY * (2 ** attempt) + random.uniform(0, 1),
                    self._BACKOFF_MAX_DELAY,
                )
                time.sleep(delay)

    def _search_with_backoff(self, **kwargs) -> dict:
        return self.__with_backoff(
            self.es.search,
            retry_status_codes=self._SEARCH_RETRY_STATUS_CODES,
            max_retries=self._SEARCH_MAX_RETRIES,
            **kwargs,
        )

    def _update_by_query_with_backoff(self, **kwargs) -> dict:
        return self.__with_backoff(
            self.es.update_by_query,
            retry_status_codes=self._UPDATE_SUBMISSION_RETRY_STATUS_CODES,
            max_retries=self._UPDATE_MAX_RETRIES,
            **kwargs,
        )

    @staticmethod
    def __is_retryable_update_failure(failure: Any) -> bool:
        if isinstance(failure, list):
            return any(
                ElasticDataSource.__is_retryable_update_failure(item)
                for item in failure
            )
        if not isinstance(failure, dict):
            return False
        if failure.get('status') in ElasticDataSource._UPDATE_RETRY_STATUS_CODES or \
                failure.get('type') == 'es_rejected_execution_exception':
            return True
        return any(
            ElasticDataSource.__is_retryable_update_failure(failure.get(key))
            for key in ('cause', 'root_cause', 'caused_by')
        )

    def __wait_for_update_task(self, task_id: str) -> dict:
        while True:
            task = self.__with_backoff(
                self.es.tasks.get,
                retry_status_codes=self._TASK_WAIT_RETRY_STATUS_CODES,
                max_retries=self._TASK_WAIT_MAX_RETRIES,
                task_id=task_id,
                wait_for_completion=True,
                timeout='5s',
            )
            if task.get('completed'):
                return task

    def __update_with_backoff(self, index: str, body: dict) -> None:
        last_failure: Any = None
        for attempt in range(self._UPDATE_MAX_RETRIES + 1):
            try:
                submission = self._update_by_query_with_backoff(
                    index=index,
                    body=body,
                    conflicts='proceed',
                    wait_for_completion=False,
                )
                task_id = submission.get('task')
                if not task_id:
                    raise DataSourceError('Elasticsearch did not return an update task ID')

                task = self.__wait_for_update_task(task_id)
                if 'error' in task:
                    last_failure = task['error']
                    if not self.__is_retryable_update_failure(last_failure):
                        raise DataSourceError(f'Update task {task_id} failed: {last_failure}')
                else:
                    response = task.get('response', {})
                    failures = response.get('failures', [])
                    if failures and not all(
                        self.__is_retryable_update_failure(failure) for failure in failures
                    ):
                        raise DataSourceError(
                            f'Update task {task_id} failed for {len(failures)} documents'
                        )
                    if failures:
                        last_failure = failures
                    elif response.get('version_conflicts', 0) > 0:
                        last_failure = f"{response['version_conflicts']} version conflicts"
                    else:
                        return
            except TransportError as exc:
                if exc.status_code not in self._UPDATE_RETRY_STATUS_CODES:
                    raise
                last_failure = exc

            if attempt == self._UPDATE_MAX_RETRIES:
                raise DataSourceError(
                    f'Update failed after {attempt + 1} attempts: {last_failure}'
                )
            delay = min(
                self._BACKOFF_BASE_DELAY * (2 ** attempt) + random.uniform(0, 1),
                self._BACKOFF_MAX_DELAY,
            )
            time.sleep(delay)

    def get_cursor_page(
        self,
        object_type: str,
        page_size: int | None = None,
        object_filters: DataSourceFilter | None = None,
        search_after: list[str] | None = None,
        session: OperableSession | None = None,
        **kwargs,
    ) -> tuple[Iterable[DataObject], list[str] | None]:
        del session, kwargs

        resp = self.__get_page_response(
            object_type,
            object_filters,
            'id',
            page_size,
            search_after=search_after
        )

        return self.__format_cursor_response(resp)

    def upsert(
        self,
        object_type: str,
        objects: Iterable[DataObject],
        provenance: str | None = None,
        chunk_size: int = 100,
        id_func=lambda x: x.id,
        merge_collections: bool | None = None,
        **kwargs
    ) -> None:
        del kwargs

        if merge_collections is False:
            msg = 'ElasticDataSource does not support turning off merge_collections'
            raise DataSourceError(msg)

        index = self.__get_index_or_alias(object_type)
        converter = self._data_object_converter_factory()
        no_of_operations = 0
        no_of_errors = 0
        for succeeded, _ in self.helpers.streaming_bulk(
                self.es,
                converter.convert(
                    ElasticUpsertInputResource(
                        index=index,
                        objects=objects,
                        id_func=id_func,
                        provenance=provenance,
                    )
                ),
                chunk_size=chunk_size,
                max_retries=self._UPDATE_MAX_RETRIES,
                initial_backoff=self._BACKOFF_BASE_DELAY,
                max_backoff=self._BACKOFF_MAX_DELAY,
                raise_on_error=False,
        ):
            no_of_operations += 1
            if not succeeded:
                no_of_errors += 1
        if no_of_errors > 0:
            raise DataSourceError(f'{no_of_errors} errors encountered '
                                  f'upserting {no_of_operations} objects')

    def update(
        self,
        object_type: str,
        updates: Iterable[DataObjectUpdate],
        provenance: str | None = None,
        candidate_key: Iterable[str] = [],
        **kwargs
    ) -> None:

        # This tries to find an object in the DataSource that matches
        # the candidate key. If found it will perform the update

        index = self.__get_index_or_alias(object_type)
        real_index_name = self._get_indices().get(index)
        converter = self._data_object_update_converter_factory()
        candidate_key_func = kwargs.get('candidate_key_func')
        errors = []
        with ThreadPoolExecutor(max_workers=self._UPDATE_MAX_CONCURRENT_TASKS) as executor:
            update_iterator = iter(updates)
            while update_batch := list(islice(update_iterator, self._UPDATE_MAX_CONCURRENT_TASKS)):
                tasks = []
                for _, update in update_batch:
                    update_candidate_key = (
                        candidate_key_func(update) if candidate_key_func else candidate_key
                    )
                    body = converter.convert(ElasticUpdateInputResource(
                        object_type=object_type,
                        update=update,
                        provenance=provenance,
                        candidate_key=update_candidate_key,
                    ))
                    tasks.append(executor.submit(
                        self.__update_with_backoff,
                        real_index_name,
                        body,
                    ))

                for task in tasks:
                    try:
                        task.result()
                    except Exception as exc:
                        errors.append(exc)
        if errors:
            raise DataSourceError(
                f'{len(errors)} updates failed: {"; ".join(map(str, errors))}'
            )

    def _summarise(
        self,
        summary: DataObject,
        ext_and: dict[str, Any] | None = None,
    ) -> None:

        loader = GroupStatterDataLoader(
            self,
            self,
            [],
            summary.source_object_type,
            summary.destination_object_type,
            'Unmanaged summariser (no audit)',
            object_filters=self._mix_in_ext_and(
                summary.object_filters,
                ext_and,
            ),
            group_statter_group_by=summary.group_by,
            group_statter_stats_fields=summary.stats_fields,
            group_statter_stats=summary.stats,
            group_statter_version=summary.version
        )
        loader.load(provenance=summary.provenance_override)

    def __format_cursor_response(
        self,
        resp: dict[str, Any]
    ) -> tuple[Iterable[DataObject], list[str] | None]:

        hits = list(resp['hits']['hits'])
        if not hits:
            return [], None

        search_after = hits[-1]['sort']
        objs = self._elastic_converter_factory().convert_list(hits)

        return objs, search_after

    def __get_index_or_alias(self, object_type: str) -> str:
        return f'{self.index_prefix}-{kebabcase(object_type)}'

    def __get_object_type(self, index: str) -> str:
        start = len(self.index_prefix) + 1
        return snakecase(index[start:])

    def _field_or_keyword(self, object_type: str, name: str) -> str:
        """
        Map our field format to Elastic's format
        """
        # If this is specifying a particular provenance source, we need to use the actual
        # field name in Elastic
        if match := re.fullmatch(r'([^\[\]]+)\[([^\[\]]+)\](\..+)?', name):
            base_name, source, suffix = match.groups()
            provenance_name = f'{base_name}{suffix or ""}'
            if object_type in self.provenance_fields \
                    and provenance_name in self.provenance_fields[object_type]:
                actual_field = f'{provenance_name}.provenance.{source}.value'
                # Keep recursion for bracketed relation attributes so normal keyword
                # mapping still applies (e.g. relation[source].id).
                if suffix is not None:
                    return self._field_or_keyword(object_type, actual_field)
                return actual_field

        # If this is a provenance field, we need to use the actual field name in Elastic
        if object_type in self.provenance_fields and name in self.provenance_fields[object_type]:
            actual_field = f'{name}.value'
            return self._field_or_keyword(object_type, actual_field)

        # If this is a runtime field, we need to use the actual field name in Elastic
        # regardless of its type
        if object_type in self.runtime_fields and name in self.runtime_fields[object_type]:
            return name

        if '.' in name:
            rc = self.relationship_config[object_type] if self.relationship_config else None
            relationship_name, remainder = name.split('.', 1)
            attribute = remainder.split('.', 1)[0]

            # Only apply relation handling when the prefix is actually a relation.
            if rc is not None and relationship_name in rc.to_one:
                if attribute == 'id':
                    return f'{name}.keyword'
                relationship_object_type = rc.to_one[relationship_name]
                attribute_type = self.attribute_types[relationship_object_type][attribute]
                if attribute_type == 'str':
                    return f'{name}.keyword'
        else:
            if name == 'id':
                return 'uid.keyword'
            # An attribute of the object
            if name in self.attribute_types[object_type]:
                field_type = self.attribute_types[object_type][name]
                if field_type == 'str':
                    return f'{name}.keyword'
                return f'{name}'
        return name

    def _prepare_get_parameters(
        self,
        object_type: str,
        object_filters: DataSourceFilter | None,
        sort_by: str | None = None,
        requested_tree: ReqFieldsTree | None = None,
    ) -> tuple[str | None, dict, list[Any] | None, dict | None]:
        """
        Prepares the real_index_name, query, fields, and runtime_mappings,
        needed for all get operations.
        `fields` and `runtime_mappings` are filtered by the fields in the requested tree,
        if one was provided.
        """

        # Prepare real_index_name
        index = self.__get_index_or_alias(object_type)
        real_index_name = self._get_indices().get(index)

        # Prepare query
        query = ElasticFilterConverter(self).convert(object_type, object_filters)

        # Prepare fields to request and their runtime_mappings.
        # Filter runtime fields to have only those in the requested tree.
        runtime_mappings = (
            dict(self.runtime_fields[object_type])
            if object_type in self.runtime_fields
            else None
        )
        fields = list(runtime_mappings.keys()) if runtime_mappings is not None else None
        if requested_tree is not None and fields is not None and runtime_mappings is not None:
            def relation_sub_tree_requested(field_name: str) -> bool:
                relation_name = field_name.split('.', 1)[0]
                return requested_tree.get_sub_tree(relation_name) is not None

            def provenanced_to_one_relation_id_requested(field_name: str) -> bool:
                if not field_name.endswith('.id.value'):
                    return False

                base_name = ElasticUtils.actual_attribute(field_name)
                if not base_name.endswith('.id'):
                    return False

                if base_name not in self.provenance_fields.get(object_type, {}):
                    return False

                relation_name = base_name.rsplit('.', 1)[0]
                to_one = self.relationship_config.get(object_type)
                return to_one is not None and to_one.to_one is not None \
                    and relation_name in to_one.to_one

            def direct_provenanced_attribute_requested(field_name: str) -> bool:
                if not field_name.endswith('.value'):
                    return False

                base_name = ElasticUtils.actual_attribute(field_name)
                if '.' in base_name:
                    return False

                if base_name not in self.provenance_fields.get(object_type, {}):
                    return False

                return (
                    requested_tree.has_attribute(base_name)
                    or len(requested_tree.attribute_names) == 0
                )

            def provenance_field_used_in_filter(field_name: str) -> bool:
                """Check whether a provenance runtime field is used in the filter."""
                if not field_name.endswith('.value'):
                    return False

                base_field_name = ElasticUtils.actual_attribute(field_name)
                return (
                    base_field_name in self.provenance_fields.get(object_type, {})
                    and object_filters is not None
                    and object_filters.and_ is not None
                    and base_field_name in object_filters.and_
                )

            # Filter fields to fetch based on whether they're in the requested tree
            fields = list(filter(
                lambda field: (
                    requested_tree.has_attribute(field)
                    or (not requested_tree.attribute_names and '.' not in field)
                    or (
                        object_filters is not None and object_filters.and_ is not None
                        and (
                            field in object_filters.and_.keys()
                            or f'{field}.id' in object_filters.and_.keys()
                            or provenance_field_used_in_filter(field)
                        )
                    )
                    or (
                        sort_by is not None and field in sort_by
                    )
                    or requested_tree.get_sub_tree(field) is not None
                    or relation_sub_tree_requested(field)
                    or provenanced_to_one_relation_id_requested(field)
                    or direct_provenanced_attribute_requested(field)
                ),
                fields,
            ))

            # Only allow the runtime mappings of these fields
            runtime_mappings = {key: runtime_mappings[key] for key in fields}

        return (
            real_index_name,
            query,
            fields,
            runtime_mappings,
        )

    @requested_fields_to_tree
    def get_by_id(
        self,
        object_type: str,
        object_ids: Iterable[DataId],
        requested_tree: ReqFieldsTree | None = None,
        **kwargs
    ) -> Iterable[DataObject]:
        del kwargs
        f = DataSourceFilter()
        f.and_ = {'_id': {'in_list': {'value': object_ids}}}
        # get_by_id is expected to return objects in the order they were asked for
        # or None if not found, hence the following rearrangement.
        return self.sort_by_id(
            self.get_list(object_type, object_filters=f, requested_tree=requested_tree),
            object_ids
        )

    @requested_fields_to_tree
    def get_list_page(
        self,
        object_type: str,
        page: int,
        object_filters: DataSourceFilter | None = None,
        sort_by: str | None = None,
        page_size: int | None = None,
        requested_tree: ReqFieldsTree | None = None,
        **kwargs
    ) -> tuple[Iterable[DataObject], int]:
        del kwargs

        resp = self.__get_page_response(
            object_type,
            object_filters,
            sort_by,
            page_size,
            page=page,
            requested_tree=requested_tree,
        )
        return (
            self._elastic_converter_factory().convert_list(
                resp['hits']['hits']
            ),
            resp['hits']['total']['value']
        )

    def __get_page_response(
        self,
        object_type: str,
        object_filters: DataSourceFilter | None,
        sort_by: str | None,
        page_size: int | None,
        page: int | None = None,
        search_after: list[Any] | None = None,
        requested_tree: ReqFieldsTree | None = None,
    ) -> dict[str, Any]:
        real_index_name, query, fields, runtime_mappings = self._prepare_get_parameters(
            object_type=object_type,
            object_filters=object_filters,
            sort_by=sort_by,
            requested_tree=requested_tree,
        )
        sort = self._build_elasticsearch_sort(object_type, sort_by)
        if page_size is None:
            page_size = self.get_page_size()
        from_ = (page - 1) * page_size if page is not None else None
        search_kwargs = {
            'from_': from_,
            'size': page_size,
            'index': real_index_name,
            'query': query,
            'sort': sort,
            'fields': fields,
            'search_after': search_after,
        }
        if runtime_mappings is not None:
            search_kwargs['runtime_mappings'] = runtime_mappings
        return self._search_with_backoff(**search_kwargs)

    def _build_elasticsearch_sort(
        self,
        object_type: str,
        sort_by: str | None
    ) -> list[dict[str, str]]:
        default_sort = {'uid.keyword': 'asc'}
        if sort_by is None:
            return [default_sort]
        if sort_by == '-id':
            return self.__build_uid_sort(True)
        if sort_by == 'id':
            return self.__build_uid_sort(False)
        return [
            self.__build_sort(object_type, sort_by),
            default_sort
        ]

    def __build_uid_sort(
        self,
        desc: bool
    ) -> list[dict[str, str]]:

        order = 'desc' if desc else 'asc'
        return [
            {
                'uid.keyword': {
                    'order': order,
                    'unmapped_type': 'keyword'
                }
            }
        ]

    def __build_sort(
        self,
        object_type: str,
        sort_by: str
    ) -> dict[str, str]:

        if sort_by.startswith('-'):
            field = self._field_or_keyword(object_type, sort_by[1:])
            order = 'desc'
        else:
            field = self._field_or_keyword(object_type, sort_by)
            order = 'asc'

        return {field: order}

    @requested_fields_to_tree
    def get_list(
        self,
        object_type: str,
        object_filters: DataSourceFilter | None = None,
        session: OperableSession | None = None,
        requested_tree: ReqFieldsTree | None = None,
        **kwargs
    ) -> Iterable[DataObject]:
        del session, kwargs

        real_index_name, query, fields, runtime_mappings = self._prepare_get_parameters(
            object_type=object_type,
            object_filters=object_filters,
            requested_tree=requested_tree,
        )
        scan_kwargs = {
            'index': real_index_name,
            'scroll': '10m',
            'size': 500,
            'query': {'query': query},
            'fields': fields,
        }
        if runtime_mappings is not None:
            scan_kwargs['runtime_mappings'] = runtime_mappings
        generator = self.helpers.scan(self.es, **scan_kwargs)

        return self._elastic_converter_factory().convert_list(generator)

    def _get_elastic_aggregations(
        self,
        object_type: str,
        elastic_aggregations: dict,
        object_filters: DataSourceFilter | None = None,
    ) -> dict:
        real_index_name, query, fields, runtime_mappings = self._prepare_get_parameters(
            object_type=object_type,
            object_filters=object_filters,
        )
        search_kwargs = {
            'size': 0,
            'index': real_index_name,
            'query': query,
            'aggregations': elastic_aggregations,
            'fields': fields,
        }
        if runtime_mappings is not None:
            search_kwargs['runtime_mappings'] = runtime_mappings
        resp = self._search_with_backoff(**search_kwargs)
        return resp['aggregations']

    def __apply_cumulative_transformation_to_aggregations_result(
        self,
        aggregations_result: AggregationResult,
    ) -> None:
        """
        Applies IN PLACE accumulation across y values in an aggregations result
        """
        accumulation = 0

        for break_down_by in aggregations_result:
            data = typing.cast(AggregationResultData, break_down_by['data'])
            for data_point in data:
                if not isinstance(data_point['y'], numbers.Real):
                    raise DataSourceError(
                        'Unable to accumulate aggregation',
                        detail=(
                            'The `cumulative` flag passed into `get_aggregations` was `True`, '
                            'but this is not supported for aggregations of a non-numerical y-axis'
                        ),
                        status_code=400,
                    )

                accumulation += data_point['y']
                data_point['y'] = accumulation

    def get_aggregations(
        self,
        object_type: str,
        object_filters: DataSourceFilter | None = None,
        *,
        x_axis: str,
        y_axis: str | None = None,
        date_interval: str | None = None,
        break_down_by: str | None = None,
        stat: str | None = None,
        stat_field: str | None = None,
        cumulative: bool | None = None,
        maximum_categories: int | None = None
    ) -> AggregationResult | None:
        result: AggregationResult

        # Call the correct aggregation method depending on the options provided.
        # These are implemented in `_ElasticAggregator` (`_aggregations.py`)
        if self.attribute_types[object_type][x_axis] == 'datetime' and date_interval:
            if break_down_by:
                result = self._get_date_aggregation_segmented(
                    object_type,
                    object_filters,
                    x_axis,
                    date_interval,
                    break_down_by,
                )
            else:
                result = self._get_date_aggregation(
                    object_type,
                    object_filters,
                    x_axis,
                    date_interval,
                )
        elif y_axis:
            # TODO SCATTER AGGREGATION
            return None
        elif self.attribute_types[object_type][x_axis] == 'str':
            if break_down_by:
                result = self._get_categorical_aggregation_segmented(
                    object_type,
                    object_filters,
                    x_axis,
                    maximum_categories or 0,  # TODO It may be a different way to say no max
                    break_down_by,
                )
            else:
                result = self._get_categorical_aggregation(
                    object_type,
                    object_filters,
                    x_axis,
                    maximum_categories or 0,  # TODO It may be a different way to say no max
                )
        else:
            # Invalid combination of options
            return None

        # Post-processing (if required)
        if cumulative:
            self.__apply_cumulative_transformation_to_aggregations_result(result)

        return result

    def get_aggregations_legacy(
        self,
        object_type: str,
        aggregations: dict,
        object_filters: DataSourceFilter | None = None,
        **kwargs
    ) -> dict:
        del kwargs
        return self._get_elastic_aggregations(object_type, aggregations, object_filters)

    def get_stats(
        self,
        object_type: str,
        stats_fields: list[str] = [],
        stats: list[str] = [],
        object_filters: DataSourceFilter | None = None,
        **kwargs
    ):
        del kwargs
        aggs = self.__get_aggs(
            object_type=object_type,
            stats_fields=stats_fields,
            stats=stats)
        agg_results = self.get_aggregations_legacy(
            object_type=object_type,
            aggregations=aggs,
            object_filters=object_filters
        )
        return self.__get_data_from_stats_aggregation(
            aggregation_result=agg_results,
            object_type=object_type,
            stats_fields=stats_fields,
            stats=stats
        )

    def __get_data_from_stats_aggregation(
            self,
            aggregation_result,
            object_type,
            stats_fields,
            stats
    ):
        stats_values = {}
        for stats_field in stats_fields:
            stats_values[stats_field] = {}
            for stat in stats:
                stat_value = self.__extract_aggregation_value(
                    aggregation_result[f'{stats_field}_{stat}'],
                    stat,
                )
                python_type = self.get_python_type_by_name(object_type, stats_field)
                if python_type == 'datetime' and stat_value is not None \
                        and stat in ['min', 'max']:
                    stat_value = datetime.fromtimestamp(stat_value / 1000)
                stats_values[stats_field][stat] = stat_value
        return {'stats': stats_values}

    def get_group_stats(
        self,
        object_type: str,
        group_by: list[str],
        stats_fields: list[str] = [],
        stats: list[str] = [],
        object_filters: DataSourceFilter | None = None,
        **kwargs
    ) -> Iterable[dict[Any, int]]:
        del kwargs

        after_key = None
        while True:
            after_key, buckets = self.__get_group_stats_page(
                object_type,
                group_by,
                stats_fields=stats_fields,
                stats=stats,
                object_filters=object_filters,
                after_key=after_key)
            if len(buckets) == 0:
                break
            yield from buckets

    def __get_group_stats_page(
        self,
        object_type: str,
        group_by: list[str],
        stats_fields: list[str] = [],
        stats: list[str] = [],
        after_key: str | None = None,
        object_filters: DataSourceFilter | None = None,
    ):
        # This will return a potentially large set of results, so we need
        # to page through them
        aggregation = {
            'counts': {
                'composite': {
                    'sources': [{
                        field: {
                            'terms': {
                                'field': self._field_or_keyword(object_type, field)
                            }
                        }
                    } for field in group_by]
                },
            }
        }
        if stats_fields is not None:
            aggregation['counts']['aggregations'] = self.__get_aggs(
                object_type,
                stats_fields,
                stats
            )
        if after_key is not None:
            aggregation['counts']['composite']['after'] = after_key
        agg_page = self.get_aggregations_legacy(
            object_type,
            aggregations=aggregation,
            object_filters=object_filters)
        after_key, buckets = self.__get_data_from_group_stats_aggregation(
            agg_page,
            object_type,
            stats_fields,
            stats
        )
        return after_key, buckets

    def __get_aggs(
            self,
            object_type: str,
            stats_fields: list,
            stats: list
    ):
        ret = {}
        for stat in stats:
            if stat == 'recent':
                agg = self.__get_recent_aggregation(object_type, stats_fields)
                ret[f'{stats_fields[0]}_{stat}'] = agg
                continue
            for stats_field in stats_fields:
                agg = {stat: {'field': self._field_or_keyword(object_type, stats_field)}}
                if stat == 'union':
                    # This is a bespoke aggregation
                    agg = self.__get_union_aggregation(object_type, stats_field)
                elif stat == 'unique':
                    agg = self.__get_unique_count_aggregation(object_type, stats_field)
                elif self.get_python_type_by_name(object_type, stats_field) == 'str' \
                        and stat in ['min', 'max']:
                    agg = self.__get_string_aggregation(object_type, stats_field, stat)
                ret[f'{stats_field}_{stat}'] = agg
        return ret

    def __get_data_from_group_stats_aggregation(
            self,
            aggregation_result,
            object_type,
            stats_fields,
            stats
    ):
        # The after_key is sent back in one request and we use it as-is in the next request
        after_key = None
        if 'after_key' in aggregation_result['counts']:
            after_key = aggregation_result['counts']['after_key']
        buckets = aggregation_result['counts']['buckets']
        # all_stats looks like:
        # [{'key': {'first_group_by': 'value_of_first_group_by'}
        #           'second_group_by': 'value_of_second_group_by'},
        #   'stats': {'count': 123,
        #             'stats_field_stat': 345}}]
        all_stats = []
        for v in buckets:
            stats_values = {'count': v['doc_count']}
            for stats_field in stats_fields:
                for stat in stats:
                    if f'{stats_field}_{stat}' not in v:  # For recent, this stat may not exist
                        continue
                    stat_value = self.__extract_aggregation_value(
                        v[f'{stats_field}_{stat}'],
                        stat,
                    )
                    python_type = self.get_python_type_by_name(object_type, stats_field)
                    if python_type == 'datetime' and stat_value is not None \
                            and stat in ['min', 'max']:
                        stat_value = datetime.fromtimestamp(stat_value / 1000)
                    if stats_field not in stats_values:
                        stats_values[stats_field] = {}
                    stats_values[stats_field][stat] = stat_value
            all_stats.append({'key': v['key'], 'stats': stats_values})

        return after_key, all_stats

    def __get_recent_aggregation(self, object_type, fields):
        """
        This function is calculating the most recent value of the first field
        based on the date in the second field.
        """
        value_field = self._field_or_keyword(object_type, fields[0])
        date_field = self._field_or_keyword(object_type, fields[1])
        agg = {
            'scripted_metric': {
                'init_script': 'state.stat = null; state.date = null',
                'map_script': f"""
                    if (doc['{date_field}'].size() > 0 && doc['{value_field}'].size() > 0) {{
                        def date = doc['{date_field}'].value;
                        if (state.date == null || date.isAfter(state.date)) {{
                            state.date = date;
                            state.stat = doc['{value_field}'].value;
                        }}
                    }}
                """,
                'combine_script': "return ['stat': state.stat, 'date': state.date]",
                'reduce_script': """
                    def ret_stat = null;
                    def ret_date = null;
                    for (a in states) {
                        if (a == null || a['stat'] == null) {
                            continue;
                        }
                        if (ret_date == null || a['date'].isAfter(ret_date)) {
                            ret_date = a['date'];
                            ret_stat = a['stat'];
                        }
                    }
                    return ret_stat;
                """
            }
        }
        return agg

    def __get_union_aggregation(self, object_type, field):
        """
        This function is building up a union of all unique terms in a field.
        The result is capped by the terms aggregation size.
        """
        field_or_keyword = self._field_or_keyword(object_type, field)

        return {
            'terms': {
                'field': field_or_keyword,
                'size': 10000,
                'order': {'_key': 'asc'},
            }
        }

    def __get_string_aggregation(self, object_type, field, stat):
        """
        This function is calculating the min and max of a string.
        Uses terms ordered by key and returns the first bucket.

        """
        field_or_keyword = self._field_or_keyword(object_type, field)

        order = 'asc' if stat == 'min' else 'desc'
        return {
            'terms': {
                'field': field_or_keyword,
                'order': {'_key': order},
                'size': 1,
            }
        }

    def __extract_aggregation_value(self, aggregation_result: dict[str, Any], stat: str) -> Any:
        if 'value' in aggregation_result:
            return aggregation_result['value']

        buckets = aggregation_result.get('buckets')
        if isinstance(buckets, list) and len(buckets) > 0:
            if stat == 'union':
                return [bucket.get('key') for bucket in buckets]
            return buckets[0].get('key')

        if stat == 'union':
            return []

        return None

    def __get_unique_count_aggregation(self, object_type, field):
        """
        This function is calculating the unique values in the given field.
        Uses cardinality, which is approximate.

        """
        field_or_keyword = self._field_or_keyword(object_type, field)

        return {
            'cardinality': {
                'field': field_or_keyword,
                'precision_threshold': 40000,
            }
        }

    def get_count(
        self,
        object_type: str,
        object_filters: DataSourceFilter | None = None,
        **kwargs
    ) -> int:
        del kwargs

        real_index_name, query, fields, runtime_mappings = self._prepare_get_parameters(
            object_type=object_type,
            object_filters=object_filters,
        )
        # We are not using es.count so that we can use runtime fields
        search_kwargs = {
            'index': real_index_name,
            'track_total_hits': True,
            'size': 0,
            'query': query,
            'fields': fields,
        }
        if runtime_mappings is not None:
            search_kwargs['runtime_mappings'] = runtime_mappings
        resp = self._search_with_backoff(**search_kwargs)
        return resp['hits']['total']['value']

    @ttl_cache(ttl=3600)
    def _get_indices(self) -> dict[str, str]:
        # Get all as the actual indexes may not have the correct prefix
        results = self.es.indices.get_alias(index='*')
        aliased_indexes = {
            alias: index
            for index, aliases in results.items()
            for alias in aliases.get('aliases', {}).keys()
            if alias.startswith(self.index_prefix)
        }
        # Non-aliased indexes
        non_aliased_indexes = {
            index: index
            for index in results.keys()
            if index.startswith(self.index_prefix)
        }
        return aliased_indexes | non_aliased_indexes

    def _real_index_to_object_type(self, index: str) -> str:
        aliases = self._get_indices()
        alias = next((k for k, v in aliases.items() if v == index), None)
        return self.__get_object_type(alias) if alias else None

    @property
    def supported_types(self):
        indexes = self._get_indices()
        return [self.__get_object_type(index_name)
                for index_name in indexes.keys()]

    def __map_type(self, type_: str) -> str:
        if type_ in ['text', 'keyword']:
            return 'str'
        if type_ == 'integer':
            return 'int'
        if type_ == 'long':
            return 'int'
        if type_ in ['float', 'double', 'half_float', 'scaled_float']:
            return 'float'
        if type_ == 'date':
            return 'datetime'
        if type_ == 'boolean':
            return 'bool'
        if type_ in ['object', 'nested', 'flattened']:
            return 'dict'
        return type_

    def __normalise_runtime_field_type(self, type_: str | None) -> str:
        if type_ in [None, 'text', 'keyword', 'str']:
            return 'keyword'
        if type_ in ['integer', 'long', 'int']:
            return 'long'
        if type_ in ['float', 'double', 'half_float', 'scaled_float']:
            return 'double'
        if type_ in ['date', 'datetime']:
            return 'date'
        if type_ in ['boolean', 'bool']:
            return 'boolean'
        return type_

    def __get_provenance_return_type(self, object_type: str, field_name: str) -> str:
        provenance_field = self.provenance_fields[object_type][field_name]
        if provenance_field.return_type is not None:
            return self.__normalise_runtime_field_type(provenance_field.return_type)

        index_or_alias_name = self.__get_index_or_alias(object_type)
        try:
            real_index_name = self._get_indices().get(index_or_alias_name)
            mapping = self.es.indices.get_mapping(index=index_or_alias_name)
        except Exception:
            return 'keyword'

        if not isinstance(mapping, dict):
            return 'keyword'

        mapping_key = real_index_name
        if mapping_key not in mapping:
            if index_or_alias_name in mapping:
                mapping_key = index_or_alias_name
            elif len(mapping) == 1:
                mapping_key = next(iter(mapping.keys()))
        if mapping_key is None or mapping_key not in mapping:
            return 'keyword'

        properties = mapping.get(mapping_key, {}).get('mappings', {}).get('properties', {})
        source_order = provenance_field.source_order[0] if provenance_field.source_order else None
        if source_order is None:
            return 'keyword'

        path = f'{field_name}.provenance.{source_order}.value'.split('.')
        current = properties
        for part in path:
            node = current.get(part)
            if not isinstance(node, dict):
                return 'keyword'
            if 'type' in node and part == path[-1]:
                return self.__normalise_runtime_field_type(node['type'])
            current = node.get('properties', {})

        return 'keyword'

    def _get_attribute_types_for_object_type(self, object_type: str) -> dict:
        index_or_alias_name = self.__get_index_or_alias(object_type)
        real_index_name = self._get_indices().get(index_or_alias_name)
        mapping = self.es.indices.get_mapping(index=index_or_alias_name)
        if not isinstance(mapping, dict):
            return {}

        mapping_key = real_index_name
        if mapping_key not in mapping:
            if index_or_alias_name in mapping:
                mapping_key = index_or_alias_name
            elif len(mapping) == 1:
                mapping_key = next(iter(mapping.keys()))
        if mapping_key is None or mapping_key not in mapping:
            return {}

        if 'properties' not in mapping[mapping_key]['mappings']:
            return {}
        properties = mapping[mapping_key]['mappings']['properties']
        standard_types = {
            'id' if property_name == 'uid' else property_name:
                # object fields (e.g. dicts, lists of dicts) have no 'type'
                # key in the mapping, only 'properties'
                self.__map_type(properties[property_name].get('type', 'object'))
            for property_name in properties
            if 'type' in properties[property_name]
            or 'properties' in properties[property_name]
        }
        runtime_types = {
            name: self.__map_type(
                self.runtime_fields[object_type][name].get('type')
                or self.runtime_fields[object_type][name].get('value', {}).get('type')
            )
            for name in self.runtime_fields[object_type].keys()
            if ElasticUtils.actual_attribute(name)
            not in self.provenance_fields.get(object_type, {})
        } if object_type in self.runtime_fields else {}

        provenance_types = {
            name: self.__map_type(
                self.__get_provenance_return_type(object_type, name)
            )
            for name in self.provenance_fields[object_type].keys()
            if not name.endswith('.id')
        } if object_type in self.provenance_fields else {}
        relationship_config = (self.relationship_config or {}).get(object_type)
        to_one = (relationship_config.to_one or {}) if relationship_config else {}
        return {
            name: type_
            for name, type_ in (standard_types | runtime_types | provenance_types).items()
            if type_ != 'dict' or name not in to_one
        }

    @ttl_cache(ttl=3600)
    def __get_attribute_types_from_host(self) -> dict[str, dict[str, str]]:
        return {
            t: self._get_attribute_types_for_object_type(t)
            for t in self.supported_types
        }

    def __get_custom_field_types_from_attribute_metadata(self) -> dict[str, dict[str, str]]:
        custom_fields = self._attribute_metadata_class().get_custom_fields()
        return {
            object_type: {
                name: field.runtime_definition['type']
                for name, field in fields.items()
            }
            for object_type, fields in custom_fields.items()
        }

    @property
    def attribute_types(self) -> dict[str, dict[str, str]]:
        return self.__merge_nested_dicts(
            self.__get_attribute_types_from_host(),
            self.__get_custom_field_types_from_attribute_metadata()
        )

    @property
    def relationship_config(self) -> dict[str, RelationshipConfig]:
        return self._relationship_cfg

    def get_to_one_relation(
        self,
        source: DataObject,
        relationship_name: str,
        **kwargs
    ) -> DataObject | None:
        del kwargs

        self.__validate_to_one_relation(source)

        if self.lazy_fetch and relationship_name in source._to_one_objects:
            return source._to_one_objects.get(relationship_name)

        to_one = self.relationship_config[source.type].to_one

        if relationship_name not in to_one:
            raise DataSourceError('Bad relationship name')

        new_source: DataObject = self.get_one(source.type, source.id)

        local_relation = new_source._to_one_objects.get(relationship_name)
        if local_relation is None:
            return None

        if self.lazy_fetch:
            return local_relation

        target_type = to_one[relationship_name]
        target_id = local_relation.id
        return self.get_one(target_type, target_id)

    def get_to_many_relations(
        self,
        source: DataObject,
        relationship_name: str,
        **kwargs
    ) -> Iterable[DataObject]:
        del kwargs

        if self.relationship_config is None:
            raise DataSourceError('There are no relationships defined')
        relationship_config = self.relationship_config[source.type]
        related_object_type = relationship_config.to_many[relationship_name]
        related_object_fk_attribute = relationship_config.foreign_keys[relationship_name]

        # Get all the related objects that point to this source object
        f = DataSourceFilter()
        f.and_ = {related_object_fk_attribute: {'eq': {'value': source.id}}}
        related_objects = self.get_list(related_object_type, object_filters=f)
        return related_objects

    def __validate_to_one_relation(self, source: DataObject) -> None:
        if self.relationship_config is None:
            raise DataSourceError('There are no relationships defined')

        if source.type not in self.relationship_config:
            raise DataSourceError('This type has no relationships')

    def __add_runtime_fields_from_provenance_fields(
        self,
    ) -> dict:
        runtime_fields = {}
        for object_type, fields in self.provenance_fields.items():
            for field_name, provenance_field in fields.items():
                if object_type not in runtime_fields:
                    runtime_fields[object_type] = {}
                runtime_fields[object_type][f'{field_name}.value'] = (
                    ElasticRuntimeFields.convert_to_request(RuntimeField(
                        type_=self.__get_provenance_return_type(object_type, field_name),
                        function='coalesce',
                        function_kwargs={
                            'fields': [
                                f'{field_name}.provenance.{source_order}.value'
                                for source_order in provenance_field.source_order
                            ],
                            'null_wins': True,
                        }
                    ))
                )
        return runtime_fields

    def __merge_nested_dicts(self, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
        merged = dict(left)
        for key, right_value in right.items():
            left_value = merged.get(key)
            if isinstance(left_value, dict) and isinstance(right_value, dict):
                merged[key] = left_value | right_value
            else:
                merged[key] = right_value
        return merged
