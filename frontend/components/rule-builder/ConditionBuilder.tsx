import React from 'react';
import { ConditionTree, Join, emptyCondition } from '../../utils/checkFormula';
import ConditionRow from './ConditionRow';
import { FormIndex, FormQuestion } from './formQuestions';

interface ConditionBuilderProps {
  tree: ConditionTree;
  form: FormIndex;
  questions: FormQuestion[];
  onChange: (tree: ConditionTree) => void;
}

const JoinPicker: React.FC<{ value: Join; onChange: (join: Join) => void; label: string }> = ({
  value,
  onChange,
  label,
}) => (
  <select
    aria-label={label}
    value={value}
    onChange={(e) => onChange(e.target.value as Join)}
    className="h-7 rounded-md border border-gray-300 bg-white px-2 text-xs font-semibold uppercase tracking-wide text-gray-700 shadow-xs dark:border-gray-700 dark:bg-gray-900 dark:text-gray-200"
  >
    <option value="and">and</option>
    <option value="or">or</option>
  </select>
);

/**
 * Conditions in groups. Within a group they are joined by one AND or OR; the
 * groups are joined by another, so "A and (B or C)" is two groups, and what
 * is checked together is shown together.
 */
const ConditionBuilder: React.FC<ConditionBuilderProps> = ({ tree, form, questions, onChange }) => {
  const several = tree.groups.length > 1;
  const update = (
    groupIndex: number,
    change: (group: ConditionTree['groups'][number]) => ConditionTree['groups'][number]
  ) => onChange({ ...tree, groups: tree.groups.map((g, i) => (i === groupIndex ? change(g) : g)) });

  return (
    <div className="space-y-2">
      {tree.groups.map((group, groupIndex) => (
        <React.Fragment key={groupIndex}>
          {groupIndex > 0 && (
            <JoinPicker
              label="Join the groups with"
              value={tree.join}
              onChange={(join) => onChange({ ...tree, join })}
            />
          )}
          <div
            className={
              several
                ? 'space-y-2 rounded-lg border border-gray-200 bg-white p-3 dark:border-gray-800 dark:bg-gray-900'
                : 'space-y-2'
            }
          >
            {group.conditions.map((condition, index) => (
              <React.Fragment key={index}>
                {index > 0 && (
                  <JoinPicker
                    label="Join these conditions with"
                    value={group.join}
                    onChange={(join) => update(groupIndex, (g) => ({ ...g, join }))}
                  />
                )}
                <ConditionRow
                  condition={condition}
                  form={form}
                  questions={questions}
                  onChange={(next) =>
                    update(groupIndex, (g) => ({
                      ...g,
                      conditions: g.conditions.map((c, i) => (i === index ? next : c)),
                    }))
                  }
                  onRemove={() => {
                    if (group.conditions.length === 1) {
                      onChange({ ...tree, groups: tree.groups.filter((_, i) => i !== groupIndex) });
                    } else {
                      update(groupIndex, (g) => ({ ...g, conditions: g.conditions.filter((_, i) => i !== index) }));
                    }
                  }}
                  canRemove={group.conditions.length > 1 || several}
                />
              </React.Fragment>
            ))}
            <button
              type="button"
              onClick={() => update(groupIndex, (g) => ({ ...g, conditions: [...g.conditions, emptyCondition()] }))}
              className="text-sm font-medium text-indigo-600 hover:text-indigo-500 dark:text-indigo-400 dark:hover:text-indigo-300"
            >
              + Add condition
            </button>
          </div>
        </React.Fragment>
      ))}
      <button
        type="button"
        onClick={() =>
          onChange({
            join: tree.join,
            groups: [...tree.groups, { join: tree.join === 'and' ? 'or' : 'and', conditions: [emptyCondition()] }],
          })
        }
        className="text-sm font-medium text-gray-600 hover:text-gray-900 dark:text-gray-400 dark:hover:text-white"
      >
        + Add a group
      </button>
    </div>
  );
};

export default ConditionBuilder;
