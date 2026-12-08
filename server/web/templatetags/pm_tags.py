from django import template

register = template.Library()


@register.filter
def get_field(form, name):
    """{{ form|get_field:name }} -> the bound field called `name`."""
    return form[name]
