"""Load only the extension bound to this product home; W1 dependencies stay small."""
from pathlib import Path
def product_extension(home):
    home=Path(home)
    if any((home/name).exists() for name in ('w06-retired.json','security-binding.json','w06-pseudonym.key','w06-audit.sqlite')):
        from ..w06.runtime import require_active_home
        require_active_home(home)
        if not (home/'member-binding.json').is_file(): raise ValueError('W06_MEMBER_BINDING_REQUIRED')
    if (home/'action-binding.json').exists():
        # W08: the W06 Agent plus the customer's action tools; see platform/fde_product/w08.
        from ..w08.agent import ActionMemberAgent
        from ..metrics.integration import active_project
        return ActionMemberAgent,{'member_binding':home/'member-binding.json','metrics_project':active_project(home)}
    if (home/'member-binding.json').exists():
        # W06: member data is served only to an identified account; see platform/fde_product/w06.
        from ..w06.agent import SecureMemberAgent
        from ..metrics.integration import active_project
        return SecureMemberAgent,{'member_binding':home/'member-binding.json','metrics_project':active_project(home)}
    if (home/'metrics-binding.json').exists():
        from ..metrics.integration import UpgradedAgent,active_project
        return UpgradedAgent,{'metrics_project':active_project(home)}
    from ..agent import Agent
    return Agent,{}
