# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

from dataclasses import dataclass
from typing import Iterable

from ...core import (
    DataObject,
    DataObjectToDataObjectOrUpdateConverter
)
from ...utils import convert_s3_to_https


class TolqcDatasetToElasticDatasetConverter(DataObjectToDataObjectOrUpdateConverter):

    @dataclass(slots=True, frozen=True, kw_only=True)
    class Config:
        pass

    __slots__ = ['__config']
    __config: Config

    def __init__(self, data_object_factory, config: Config) -> None:
        super().__init__(data_object_factory)
        self.__config = config
        self._data_object_factory = data_object_factory

    def convert(self, data_object: DataObject) -> Iterable[DataObject]:
        target_attributes = {}
        target_to_one = {}

        if data_object.dataset_status is not None:
            target_attributes['status'] = data_object.dataset_status.dataset_status_type.id
        if data_object.data_assn:
            runs = list(data_object.data_assn)
            target_to_one['species'] = self._data_object_factory(
                'species',
                runs[0].data.sample.specimen.species.taxon_id
            )

        # Currently we need to combine lists of images from different metric instances
        # into a single list per metric
        # Later we will only convert the metric that has passed QC
        for metric in ['genomescope', 'smudgeplot']:
            rel_name = f'{metric}_metrics'
            if hasattr(data_object, rel_name):
                metrics = getattr(data_object, rel_name)
                for metric_instance in metrics:
                    if metric_instance.folder is not None \
                            and metric_instance.folder.image_file_list is not None:
                        if f'{metric}_images' not in target_attributes:
                            target_attributes[f'{metric}_images'] = []
                        target_attributes[f'{metric}_images'].extend([
                            {
                                'url':
                                    convert_s3_to_https(
                                        f'{metric_instance.folder.folder_location.uri_prefix}'
                                        f'/{metric_instance.folder.id}'
                                        '/' + file.get('file', '')
                                    ),
                                'caption': file.get('caption')
                            }
                            for file in metric_instance.folder.image_file_list
                        ])

        ret = self._data_object_factory(
            'dataset',
            data_object.id,
            attributes={k: v for k, v in target_attributes.items() if v is not None},
            to_one=target_to_one
        )
        yield ret
