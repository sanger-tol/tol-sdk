# SPDX-FileCopyrightText: 2024 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

import json
from dataclasses import dataclass
from typing import Iterable

from ...core import (
    DataObject,
    DataObjectToDataObjectOrUpdateConverter
)


class ElasticSpeciesToStsSpeciesConverter(
        DataObjectToDataObjectOrUpdateConverter):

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
        if data_object is not None:
            legislation = {}
            for att in [
                'echabs92', 'habreg_2017', 'marhabreg-2017',
                'waca_1981', 'isb_wildlife_act_1976',
                'protection_of_badgers_act_1992',
                'cites_category', 'conservation_list',
                'redlist_category', 'redlist_population_trend',
                'redlist_scopes'
            ]:
                att_value = data_object.get_field_by_name(att)
                if att_value is not None:
                    legislation[att] = att_value
            attributes = {
                'legislation': json.dumps(legislation, default=str)
                if legislation != {} else None,
                'family_representative': data_object.family_representative,
                'prefix': data_object.tolid_prefix
            }
            # Don't override the genome size as it may be already set
            if data_object.genome_size is not None:
                attributes['genome_size'] = data_object.genome_size
            yield self._data_object_factory(
                'species',
                data_object.id,
                attributes=attributes
            )
