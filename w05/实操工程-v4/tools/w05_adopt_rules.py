"""Use the same explicit lifecycle CLI, selecting the rule-evidence adapter."""
from pathlib import Path
import importlib.util
ROOT=Path(__file__).resolve().parents[1]
def load(n,p):
 s=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
cli=load('rule_cli_base',ROOT/'tools/w05_adopt.py');adapter=load('rule_cli_adapter',ROOT/'customer/w05/rule_adoption.py')
cli.m.AdoptionRun=adapter.RuleAdoptionRun
if __name__=='__main__':cli.main()
