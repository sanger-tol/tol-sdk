# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

from typing import Any, Literal

from ..core import FieldName, RuntimeField, RuntimeFields


class ElasticRuntimeFields(RuntimeFields):
    NULL_SENTINEL = '__TOL_PROVENANCE_NULL__'

    @classmethod
    def convert_to_request(cls, runtime_field: RuntimeField):
        if runtime_field.function is not None:
            function_script_generator = getattr(cls, f'{runtime_field.function}_script')
            script, params = function_script_generator(
                _return_type=runtime_field.type_,
                **runtime_field.function_kwargs or {}
            )

            return {
                'type': runtime_field.type_,
                'script': {
                    'source': script,
                    'params': params
                }
            }
        elif runtime_field.script is not None:
            return {
                'type': runtime_field.type_,
                'script': {'source': runtime_field.script}
            }
        else:
            return {'type': runtime_field.type_}

    @classmethod
    def __generate_dependencies_exist_guard(cls, dependencies: list[str]):
        if dependencies:
            # We have to add an explicit guard in the Elastic script in case a field does not
            # exist on the current document. If it tries to access such a field, the whole
            # request will fail returning 500, when users are expecting it to silently ignore
            # unavailable fields
            return ' && '.join([
                f"doc.containsKey('{dep}') && "
                f"doc['{dep}'].size() > 0" for dep in dependencies
            ])
        else:
            # If this runtime field has no dependencies, there doesn't need to be a guard,
            # so return a condition that always passes
            return '1==1'

    @classmethod
    def generate_function_script(
        cls,
        *,
        dependencies: list[str],
        function_body: str,
        function_default: str = '',  # An empty string is instead of `| None`
    ) -> str:
        """
        The main part of the script comes from `function_body`, but this method should be wrapped
        around it to add an if guard for dependencies that may not exist.
        If there's a `function_default`, it will be used in the script instead of `function_body`
        if the if guard for the dependencies fails.
        """
        dependencies_guard_condition = cls.__generate_dependencies_exist_guard(dependencies)

        if_clause = f"""
            if ({dependencies_guard_condition}) {{
                {function_body}
            }}
        """
        else_clause = f"""
            else {{
                {function_default}
            }}
        """

        return if_clause + (else_clause if function_default else '')

    @classmethod
    def if_script(
        cls,
        *,
        _return_type='keyword',
        condition: FieldName,
        value_if_true: FieldName,
        value_if_false: FieldName
    ) -> tuple[str, dict[str, Any]]:
        keyword = '.keyword' if _return_type == 'keyword' else ''

        script = cls.generate_function_script(
            dependencies=[condition, f'{value_if_true}{keyword}', f'{value_if_false}{keyword}'],
            function_body=f"""
                if (doc['{condition}'].value) {{
                    emit(doc['{value_if_true}{keyword}'].value);
                }} else {{
                    emit(doc['{value_if_false}{keyword}'].value);
                }}
            """
        )
        return script, {}

    @classmethod
    def coalesce_script(
        cls,
        *,
        _return_type: str = 'keyword',
        fields: list[FieldName],
        null_wins: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        keyword = '.keyword' if _return_type == 'keyword' else ''
        if _return_type == 'date':
            emit_value = 'value.toInstant().toEpochMilli()'
        elif _return_type == 'long':
            emit_value = '((Number) value).longValue()'
        elif _return_type == 'double':
            emit_value = '((Number) value).doubleValue()'
        else:
            emit_value = 'value'
        if null_wins and _return_type == 'keyword':
            # sentinel is a real indexed keyword value written at upsert time;
            # standard size > 0 check is sufficient to find it.
            function_body = 'else '.join(
                [
                    f"if (doc.containsKey('{field}{keyword}') "
                    f"&& doc['{field}{keyword}'].size() > 0) {{"
                    f"for (def value : doc['{field}{keyword}']) {{emit({emit_value});}}"
                    f'return;'
                    f'}}'
                    for field in fields
                ]
            )
        else:
            function_body = 'else '.join(
                [
                    f"if (doc.containsKey('{field}{keyword}') "
                    f"&& doc['{field}{keyword}'].size() > 0) {{"
                    f"for (def value : doc['{field}{keyword}']) {{emit({emit_value});}}"
                    f'}}'
                    for field in fields
                ]
            )

        script = cls.generate_function_script(
            dependencies=[],  # No dependencies as we check in function_body
            function_body=function_body
        )
        return script, {}

    @classmethod
    def math_script(
        cls,
        *,
        _return_type='NOT REQUIRED FOR THIS FUNCTION',
        first: FieldName,
        second: FieldName,
        operation: Literal['+', '-', '*', '/'] = '/'
    ) -> tuple[str, dict[str, Any]]:
        del _return_type
        script = cls.generate_function_script(
            dependencies=[first, second],
            function_body=f"""
                emit(doc['{first}'].value {operation} doc['{second}'].value)
            """
        )
        return script, {}

    @classmethod
    def min_script(
        cls,
        *,
        _return_type='NOT REQUIRED FOR THIS FUNCTION',
        first: FieldName,
        second: FieldName
    ) -> tuple[str, dict[str, Any]]:
        del _return_type
        script = cls.generate_function_script(
            dependencies=[first, second],
            function_body=f"""
                emit(Math.min(doc['{first}'].value, doc['{second}'].value));
            """
        )
        return script, {}

    @classmethod
    def max_script(
        cls,
        *,
        _return_type='NOT REQUIRED FOR THIS FUNCTION',
        first: FieldName,
        second: FieldName
    ) -> tuple[str, dict[str, Any]]:
        del _return_type
        script = cls.generate_function_script(
            dependencies=[first, second],
            function_body=f"""
                emit(Math.max(doc['{first}'].value, doc['{second}'].value));
            """
        )
        return script, {}

    @classmethod
    def date_interval_script(
        cls,
        *,
        _return_type='NOT REQUIRED FOR THIS FUNCTION',
        start_date: FieldName,
        end_date: FieldName,
        unit: Literal['seconds', 'minutes', 'hours', 'days', 'months', 'years'] = 'days'
    ) -> tuple[str, dict[str, Any]]:
        del _return_type
        script = cls.generate_function_script(
            dependencies=[start_date, end_date],
            function_body=f"""
                ZonedDateTime start = doc['{start_date}'].value;
                ZonedDateTime end = doc['{end_date}'].value;
                long differenceInMillis = ChronoUnit.{unit.upper()}.between(start, end);
                emit(differenceInMillis);
            """
        )
        return script, {}

    @classmethod
    def latest_date_script(
        cls,
        *,
        _return_type='NOT REQUIRED FOR THIS FUNCTION',
        date_fields: list[FieldName],
        allow_missing: bool = True
    ) -> tuple[str, dict[str, Any]]:
        del _return_type
        deps = date_fields if not allow_missing else []
        script = cls.generate_function_script(
            dependencies=deps,
            function_body="""
                ZonedDateTime latestDate = null;
                for (int i = 0; i < params.dates.size(); i++) {
                    String dep = params.dates.get(i);
                    if (doc.containsKey(dep) && doc[dep].size() > 0) {
                        ZonedDateTime currentDate = doc[dep].value;
                        if (latestDate == null || currentDate.isAfter(latestDate)) {
                            latestDate = currentDate;
                        }
                    }
                }
                if (latestDate != null) {
                    emit(latestDate.toInstant().toEpochMilli());
                }
            """
        )
        return script, {'dates': date_fields}

    @classmethod
    def substring_script(
        cls,
        *,
        _return_type='keyword',
        field: FieldName,
        start: int,
        end: int,
    ) -> tuple[str, dict[str, Any]]:
        """Extract a substring, clamping indices to the available string length."""
        keyword = '.keyword' if _return_type == 'keyword' else ''

        script = cls.generate_function_script(
            dependencies=[f'{field}{keyword}'],
            function_body=f"""
                String value = doc['{field}{keyword}'].value;
                emit(value.substring({start} < value.length() ? {start} : value.length(),
                                     {end} < value.length() ? {end} : value.length()));
            """
        )
        return script, {}

    @classmethod
    def concatenate_script(
        cls,
        *,
        _return_type='keyword',
        first: FieldName,
        second: FieldName
    ) -> tuple[str, dict[str, Any]]:
        keyword = '.keyword' if _return_type == 'keyword' else ''

        script = cls.generate_function_script(
            dependencies=[f'{first}{keyword}', f'{second}{keyword}'],
            function_body=f"emit(doc['{first}{keyword}'].value + doc['{second}{keyword}'].value);"
        )
        return script, {}
